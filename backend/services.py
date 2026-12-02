import hashlib
import html
import json
from datetime import date
from decimal import Decimal
from uuid import uuid4
from unicodedata import normalize
from sqlalchemy import select, update
from sqlalchemy.orm import Session
from sqlalchemy.exc import IntegrityError
from fastapi import HTTPException
from backend.database import SessionLocal
from backend.models import (
    ReceivingSession,
    PurchaseOrder,
    SKU,
    AuditEvent,
    Claim,
    IdempotencyKey,
    Vendor,
    utcnow,
)

DISCLAIMER = "Proposed Commercial Discrepancy Claim — Subject to Vendor Confirmation. Statutory GST Debit/Credit Note adjustments remain in accounting ERP."
STATES = [
    "INTAKE",
    "INVOICE_EXTRACTED",
    "VOICE_CLARIFICATION_NEEDED",
    "SUPERVISOR_CONFIRMED",
    "PENDING_MANAGER_APPROVAL",
    "COMMITTED_GRN_AND_CLAIM",
    "VENDOR_DISPATCHED",
    "RESOLVED",
]
D = Decimal


def money(value: Decimal) -> str:
    return str(value.quantize(D("0.01")))


def get_session(db: Session, sid: str) -> ReceivingSession:
    session = db.get(ReceivingSession, sid)
    if session is None:
        raise HTTPException(404, "Receiving session not found")
    return session


def lock_receiving_session(db: Session, sid: str) -> ReceivingSession:
    if db.bind.dialect.name == "sqlite":
        db.connection().exec_driver_sql("BEGIN IMMEDIATE")
    session = db.scalar(
        select(ReceivingSession).where(ReceivingSession.id == sid).with_for_update()
    )
    if not session:
        raise HTTPException(404, "Receiving session not found")
    return session


def require_state(session: ReceivingSession, *states: str) -> None:
    if session.state not in states:
        raise HTTPException(
            409, f"Action unavailable in {session.state}; expected {states}"
        )


def audit(
    db: Session, sid: str, action: str, actor: str, before: dict, after: dict
) -> None:
    previous = db.scalar(
        select(AuditEvent)
        .where(AuditEvent.session_id == sid)
        .order_by(AuditEvent.id.desc())
    )
    previous_hash = previous.hash if previous else "0" * 64
    timestamp = utcnow()
    content = json.dumps(
        {
            "session_id": sid,
            "action": action,
            "actor": actor,
            "before": before,
            "after": after,
            "timestamp": timestamp.isoformat(),
            "previous": previous_hash,
        },
        sort_keys=True,
        default=str,
    )
    db.add(
        AuditEvent(
            session_id=sid,
            action=action,
            actor=actor,
            before_json=before,
            after_json=after,
            previous_hash=previous_hash,
            hash=hashlib.sha256(content.encode()).hexdigest(),
            created_at=timestamp,
        )
    )
    db.flush()


def transition(db: Session, session: ReceivingSession, state: str, actor: str) -> None:
    clean_receipt = (session.state, state) == (
        "PENDING_MANAGER_APPROVAL",
        "COMMITTED_GRN",
    )
    if not clean_receipt and (
        state not in STATES
        or session.state not in STATES
        or STATES.index(state) != STATES.index(session.state) + 1
    ):
        raise HTTPException(409, f"Illegal transition {session.state} -> {state}")
    audit(
        db,
        session.id,
        "STATE_TRANSITION",
        actor,
        {"state": session.state},
        {"state": state},
    )
    session.state = state


def fields(invoice: dict):
    for key, field in invoice.items():
        if key == "line_items":
            for index, line in enumerate(field):
                for name, value in line.items():
                    yield f"line_items.{index}.{name}", value
        else:
            yield key, field


def open_po_lines(lines: list[dict]) -> list[dict]:
    return [line for line in lines if D(line["remaining"]) > 0]


def reference_key(value: str) -> str:
    return "".join(normalize("NFKC", value).split()).casefold()


def invoice_financial_year(invoice: dict) -> int | None:
    value = (invoice.get("invoice_date") or {}).get("value", "").strip()
    try:
        issued = date.fromisoformat(value)
    except ValueError:
        return None
    if issued.isoformat() != value:
        return None
    return issued.year if issued.month >= 4 else issued.year - 1


def check_invoice_reference(
    db: Session,
    session: ReceivingSession,
    invoice: dict,
    *,
    allow_legacy_date: bool = False,
) -> None:
    reference = reference_key(invoice["invoice_number"]["value"])
    if not reference:
        raise HTTPException(422, "Enter the verified supplier invoice reference")
    po = db.get(PurchaseOrder, session.po_id)
    vendor = db.get(Vendor, po.vendor_id)
    if reference_key(invoice["gstin"]["value"]) != reference_key(vendor.gstin):
        raise HTTPException(
            422, "The supplier GSTIN on the invoice must match the supplier on the PO"
        )
    financial_year = invoice_financial_year(invoice)
    if financial_year is None and not (
        allow_legacy_date and "invoice_date" not in invoice
    ):
        raise HTTPException(422, "Enter the printed invoice date as YYYY-MM-DD")
    posted = db.execute(
        select(ReceivingSession, IdempotencyKey.result)
        .join(PurchaseOrder, ReceivingSession.po_id == PurchaseOrder.id)
        .join(IdempotencyKey, IdempotencyKey.session_id == ReceivingSession.id)
        .where(
            PurchaseOrder.vendor_id == po.vendor_id, ReceivingSession.id != session.id
        )
        .order_by(ReceivingSession.created_at, ReceivingSession.id)
    )
    for previous, result in posted:
        previous_invoice = previous.data.get("invoice", {})
        number = previous_invoice.get("invoice_number", {}).get("value", "")
        if reference_key(number) != reference:
            continue
        previous_year = invoice_financial_year(previous_invoice)
        if (
            financial_year is None
            or previous_year is None
            or previous_year == financial_year
        ):
            history = (
                " The earlier invoice has no verified date; review that receipt before posting."
                if previous_year is None
                else " Review the original receipt or correct the invoice reference."
            )
            raise HTTPException(
                409,
                f"Duplicate supplier invoice. Already posted on {previous.po_id} as {result['grn_id']}.{history}",
            )


def reconcile(
    po_lines: list[dict], invoice: dict, counts: list[dict], master: dict[str, dict]
) -> dict:
    dock = {row["sku"]: row for row in counts}
    billed = {row["sku"]["value"]: row for row in invoice["line_items"]}
    active = open_po_lines(po_lines)
    if len(dock) != len(counts) or set(dock) != {row["sku"] for row in active}:
        raise ValueError("Confirm each outstanding PO line exactly once")
    if len(billed) != len(invoice["line_items"]):
        raise ValueError("Duplicate invoice SKUs require invoice correction")
    results = []
    total = D("0")
    for po in active:
        sku = po["sku"]
        count = dock[sku]
        acc, dmg, short = (D(str(count[k])) for k in ("accepted", "damaged", "short"))
        expected = D(po["remaining"])
        if (
            min(acc, dmg, short) < 0
            or acc + dmg + short != expected
            or any(q != q.to_integral_value() for q in (acc, dmg, short))
        ):
            raise ValueError(
                f"{sku}: whole-carton accepted + damaged + short must equal {expected}"
            )
        inv = billed.get(sku)
        if not inv:
            raise ValueError(f"{sku}: missing invoice line")
        qty, rate, po_rate = (
            D(str(inv["quantity"]["value"])),
            D(str(inv["unit_rate"]["value"])),
            D(po["unit_rate"]),
        )
        if not qty.is_finite() or not rate.is_finite() or qty < 0 or rate < 0:
            raise ValueError("Invalid invoice quantity or rate")
        wrong = (
            inv["uom"]["value"] != master[sku]["base_uom"]
            or inv["pack_size"]["value"] != master[sku]["pack_size"]
        )
        billed_short = max(D("0"), qty - acc - dmg)
        billed_damaged = min(dmg, max(D("0"), qty - acc))
        components = {
            "SHORT_DELIVERY": money(billed_short * po_rate),
            "DAMAGED_GOODS": money(billed_damaged * po_rate),
            "PRICE_MISMATCH": money(qty * max(D("0"), rate - po_rate)),
        }
        claim = sum((D(v) for v in components.values()), D("0"))
        flags = [k for k, value in components.items() if D(value) > 0]
        if wrong:
            flags.append("WRONG_SKU_OR_PACK")
        if short:
            flags.append("PARTIAL_DELIVERY")
        results.append(
            {
                "sku": sku,
                "ordered": str(expected),
                "po_rate": money(po_rate),
                "invoice_qty": str(qty),
                "invoice_rate": money(rate),
                "accepted": str(acc),
                "damaged": str(dmg),
                "short": str(short),
                "backorder": str(short),
                "components": components,
                "flags": flags,
                "claim": money(claim),
            }
        )
        total += claim
    extras = sorted(set(billed) - set(dock))
    return {
        "lines": results,
        "total": money(total),
        "blocking_pack_mismatch": any(
            "WRONG_SKU_OR_PACK" in row["flags"] for row in results
        )
        or bool(extras),
        "unexpected_skus": extras,
        "disclaimer": DISCLAIMER,
    }


def commit(sid: str, key: str, actor: str) -> dict:
    if not key.strip() or len(key) > 200:
        raise HTTPException(422, "Idempotency key must contain 1–200 characters")
    with SessionLocal() as db:
        # A database lock serializes all contenders, including separate workers.
        if db.bind.dialect.name == "sqlite":
            db.connection().exec_driver_sql("BEGIN IMMEDIATE")
        else:
            db.execute(
                select(ReceivingSession)
                .where(ReceivingSession.id == sid)
                .with_for_update()
            )
        try:
            old = db.get(IdempotencyKey, key)
            if old:
                if old.session_id != sid:
                    raise HTTPException(
                        409, "Idempotency key belongs to another session"
                    )
                result = {**old.result, "idempotent_replay": True}
                audit(db, sid, "IDEMPOTENT_REPLAY", actor, {}, result)
                db.commit()
                return result
            session = get_session(db, sid)
            require_state(session, "PENDING_MANAGER_APPROVAL")
            if db.scalar(
                select(IdempotencyKey).where(IdempotencyKey.session_id == sid)
            ):
                raise HTTPException(
                    409, "Session already committed under a different key"
                )
            data = session.data
            if not data.get("invoice_verified") or not data.get("counts"):
                raise HTTPException(
                    409, "Invoice and dock counts require human verification"
                )
            from backend.assurance import receipt_hash, check_damage

            driver = data.get("driver_attestation")
            if not driver or driver["snapshot_hash"] != receipt_hash(session):
                raise HTTPException(
                    409, "A driver co-signature on this exact receipt is required"
                )
            if check_damage(data)["requires_clarification"]:
                raise HTTPException(
                    409, "Clarify the photo and voice damage mismatch before commit"
                )
            match = data["reconciliation"]
            if match["blocking_pack_mismatch"]:
                raise HTTPException(
                    409, "Wrong SKU or pack must be corrected before commit"
                )
            if any(D(row["damaged"]) > 0 for row in match["lines"]) and not data.get(
                "evidence"
            ):
                raise HTTPException(
                    409, "Damage evidence is required for damaged goods"
                )
            po = db.get(PurchaseOrder, session.po_id)
            if db.bind.dialect.name != "sqlite":
                po = db.scalar(
                    select(PurchaseOrder)
                    .where(PurchaseOrder.id == session.po_id)
                    .with_for_update()
                    .execution_options(populate_existing=True)
                )
                # Serialize invoice identity checks even across different POs of this supplier.
                db.execute(
                    select(Vendor.id).where(Vendor.id == po.vendor_id).with_for_update()
                )
            check_invoice_reference(
                db, session, data["invoice"], allow_legacy_date=True
            )
            remaining = {line["sku"]: D(line["remaining"]) for line in po.lines}
            quoted = {line["sku"]: D(line["ordered"]) for line in match["lines"]}
            if {k: v for k, v in remaining.items() if v} != {
                k: v for k, v in quoted.items() if v
            }:
                raise HTTPException(
                    409,
                    "PO changed since reconciliation; start a fresh receiving session",
                )
            current_match = reconcile_receipt(db, session, po)
            if current_match != match:
                raise HTTPException(
                    409,
                    "This receipt's claim math has changed. Start a fresh receiving session and review the recalculated amount before approval.",
                )
            suffix = uuid4().hex[:12].upper()
            year = utcnow().year
            grn_id = f"GRN-{year}-{suffix}"
            claim_id = f"CLM-{year}-{suffix}" if D(match["total"]) > 0 else None
            for row in match["lines"]:
                db.execute(
                    update(SKU)
                    .where(SKU.id == row["sku"])
                    .values(
                        sellable=SKU.sellable + D(row["accepted"]),
                        quarantine=SKU.quarantine + D(row["damaged"]),
                    )
                )
            balances = {row["sku"]: row["backorder"] for row in match["lines"]}
            po.lines = [
                {
                    **line,
                    "remaining": balances.get(line["sku"], line["remaining"]),
                }
                for line in po.lines
            ]
            po.status = (
                "OPEN" if any(D(row["remaining"]) for row in po.lines) else "CLOSED"
            )
            if claim_id:
                db.add(
                    Claim(
                        id=claim_id,
                        session_id=sid,
                        grn_id=grn_id,
                        total=D(match["total"]),
                        data=match,
                    )
                )
            result = {
                "claim_id": claim_id,
                "grn_id": grn_id,
                "idempotent_replay": False,
            }
            db.add(IdempotencyKey(key=key, session_id=sid, result=result))
            transition(
                db,
                session,
                "COMMITTED_GRN_AND_CLAIM" if claim_id else "COMMITTED_GRN",
                actor,
            )
            session.data = {**data, "commit": result}
            audit(
                db,
                sid,
                "GRN_AND_CLAIM_COMMITTED" if claim_id else "GRN_COMMITTED",
                actor,
                {"state": "PENDING_MANAGER_APPROVAL"},
                {**result, "reconciliation": match},
            )
            db.commit()
            return result
        except IntegrityError:
            db.rollback()
            raise HTTPException(
                409,
                "A concurrent commit already reserved this session or idempotency key",
            )
        except Exception:
            db.rollback()
            raise


def reconcile_receipt(
    db: Session,
    session: ReceivingSession,
    po: PurchaseOrder,
    counts: list[dict] | None = None,
) -> dict:
    master = {
        sku.id: {"base_uom": sku.base_uom, "pack_size": sku.pack_size}
        for sku in db.scalars(select(SKU))
    }
    return reconcile(
        po.lines,
        session.data["invoice"],
        session.data["counts"] if counts is None else counts,
        master,
    )


def confirm_counts(
    sid: str,
    counts: list[dict],
    actor: str,
    *,
    staged_revision: int | None = None,
    count_revision: int | None = None,
) -> None:
    with SessionLocal.begin() as db:
        session = lock_receiving_session(db, sid)
        require_state(session, "VOICE_CLARIFICATION_NEEDED")
        require_count_revision(session, count_revision)
        if staged_revision is not None and (
            session.data.get("voice_stage_revision", 0) != staged_revision
            or session.data.get("pending_voice_counts") != counts
        ):
            raise HTTPException(
                409, "Counts changed; stage and confirm the latest breakdown"
            )
        if not session.data.get("invoice_verified"):
            raise HTTPException(409, "Verify invoice fields before confirming counts")
        po = db.get(PurchaseOrder, session.po_id)
        reconcile_receipt(db, session, po, counts)
        audit(
            db,
            sid,
            "DOCK_COUNTS_CONFIRMED",
            actor,
            session.data.get("proposal", {}),
            {"counts": counts},
        )
        from backend.assurance import check_damage

        session.data = {
            **session.data,
            "damage_check": check_damage(session.data, counts),
            "counts": counts,
            "confirmed_by": actor,
            "pending_voice_counts": None,
        }
        transition(db, session, "SUPERVISOR_CONFIRMED", actor)


def require_count_revision(session: ReceivingSession, revision: int | None) -> None:
    if revision is not None and session.data.get("count_revision", 0) != revision:
        raise HTTPException(409, "Counts changed; review the latest breakdown")


def explicit_voice_confirmation(transcript: str) -> bool:
    import re

    normalized = re.sub(r"[^\w\s]", "", transcript.casefold()).strip()
    return normalized in {
        "haan confirm karo",
        "haan confirm",
        "yes confirm",
        "confirm breakdown",
        "हाँ कन्फर्म करो",
        "हां कन्फर्म करो",
    }


def dispatch(claim_id: str) -> dict:
    with SessionLocal() as db:
        claim = db.get(Claim, claim_id)
        if not claim:
            raise HTTPException(404, "Claim not found")
        session = get_session(db, claim.session_id)
        po = db.get(PurchaseOrder, session.po_id)
        vendor = db.get(Vendor, po.vendor_id)
        lines = claim.data["lines"]
        hashes = [e["sha256"] for e in session.data.get("evidence", [])]
        math = "\n".join(
            f"{r['sku']}: shortage INR {r['components']['SHORT_DELIVERY']} + damage INR {r['components']['DAMAGED_GOODS']} + rate variance INR {r['components']['PRICE_MISMATCH']} = INR {r['claim']}"
            for r in lines
        )
        message = f"Namaste {vendor.name},\nRegarding {po.id}, invoice {session.data['invoice']['invoice_number']['value']}:\n{math}\nProposed total: INR {money(claim.total)}.\nEvidence SHA-256: {', '.join(hashes) or 'No damage evidence'}\nEvidence packet: /api/claims/{claim.id}/dispatch\nPlease confirm the discrepancy and proposed settlement.\n{DISCLAIMER}"
        voucher = {
            "voucher_type": "ProposedCommercialDiscrepancy",
            "external_id": claim.id,
            "grn_id": claim.grn_id,
            "vendor": vendor.name,
            "currency": "INR",
            "amount": money(claim.total),
            "lines": lines,
            "evidence_sha256": hashes,
            "driver_attestation": session.data.get("driver_attestation"),
            "posting_status": "REVIEW_REQUIRED",
            "gst_posting": False,
            "disclaimer": DISCLAIMER,
        }
        rows = "".join(
            f"<tr><td>{html.escape(r['sku'])}</td><td>{r['accepted']} / {r['damaged']} / {r['short']}</td><td>{r['components']['SHORT_DELIVERY']}</td><td>{r['components']['DAMAGED_GOODS']}</td><td>{r['components']['PRICE_MISMATCH']}</td><td>{r['claim']}</td></tr>"
            for r in lines
        )
        images = "".join(
            f'<img width="260" src="{html.escape(e["url"])}"><p>{html.escape(e["sha256"])} · {html.escape(e["timestamp"])}</p>'
            for e in session.data.get("evidence", [])
        )
        driver = session.data.get("driver_attestation", {})
        driver_summary = (
            "<h2>Driver acknowledgment</h2><p>"
            + html.escape(json.dumps(driver, ensure_ascii=False))
            + "</p>"
        )
        if driver.get("artifact_url") and driver.get("method") == "SIGNATURE":
            driver_summary += (
                '<img width="300" alt="Driver signature" src="'
                + html.escape(driver["artifact_url"])
                + '">'
            )
        packet = f'<!doctype html><html><meta charset="utf-8"><title>{claim.id}</title><style>body{{font:16px Arial;margin:40px;color:#111}}table{{border-collapse:collapse;width:100%}}td,th{{border:1px solid #999;padding:10px}}p{{overflow-wrap:anywhere}}@media print{{button{{display:none}}}}</style><button onclick="window.print()">Print claim packet</button><h1>Commercial Discrepancy Claim</h1><p>{claim.id} · {claim.grn_id} · {html.escape(vendor.name)}</p><table><tr><th>SKU</th><th>Accepted / Quarantine / Short</th><th>Short INR</th><th>Damage INR</th><th>Rate INR</th><th>Claim INR</th></tr>{rows}</table><h2>Total INR {money(claim.total)}</h2>{images}{driver_summary}<p>{html.escape(message)}</p><footer>{DISCLAIMER}</footer></html>'
        return {
            "message": message,
            "erp_payload": voucher,
            "printable_html": packet,
            "whatsapp": vendor.whatsapp,
        }
