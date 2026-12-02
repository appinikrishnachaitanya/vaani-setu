import copy
import io
from uuid import uuid4
from decimal import Decimal
from PIL import Image, UnidentifiedImageError
from fastapi import APIRouter, File, Form, UploadFile, Header, HTTPException
from fastapi.responses import HTMLResponse
from sqlalchemy import select, func
from sqlalchemy.exc import IntegrityError
from backend.config import settings, ROOT
from backend.database import SessionLocal
from backend.models import (
    ReceivingSession,
    PurchaseOrder,
    Vendor,
    SKU,
    AgentTrace,
    AuditEvent,
    Claim,
    ClaimCreditNote,
    IdempotencyKey,
    EvidenceBlob,
)
from backend.schemas import (
    NewSession,
    Verify,
    Confirm,
    Approve,
    ClaimStatus,
    RecordCreditNote,
    ExtractedInvoiceSchema,
    missing_invoice_date,
)
from backend.services import (
    get_session,
    lock_receiving_session,
    require_state,
    audit,
    transition,
    fields,
    money,
    check_invoice_reference,
    open_po_lines,
    reference_key,
)
from backend.agent.tools import ReceivingTools
from backend.agent.vaanisetu_agent import VaaniSetuCoordinator
from backend.events import hub

router = APIRouter(prefix="/api")


def serialize(row) -> dict:
    from datetime import datetime, timezone

    def value_for_json(value):
        if isinstance(value, Decimal):
            return str(value)
        if isinstance(value, datetime):
            aware = value if value.tzinfo else value.replace(tzinfo=timezone.utc)
            return aware.isoformat()
        return value

    return {
        column.name: value_for_json(getattr(row, column.name))
        for column in row.__table__.columns
    }


def snapshot(sid: str) -> dict:
    with SessionLocal() as db:
        session = get_session(db, sid)
        data = {k: v for k, v in session.data.items() if not k.endswith("_path")}
        from backend.assurance import receipt_hash
        from backend.mission import mission_snapshot

        data["receipt_hash"] = receipt_hash(session)
        data["mission"] = mission_snapshot(
            session, db.get(PurchaseOrder, session.po_id)
        )
        return {
            **serialize(session),
            "data": data,
            "traces": [
                serialize(t)
                for t in db.scalars(
                    select(AgentTrace)
                    .where(AgentTrace.session_id == sid)
                    .order_by(AgentTrace.id)
                )
            ],
            "audit": [
                serialize(a)
                for a in db.scalars(
                    select(AuditEvent)
                    .where(AuditEvent.session_id == sid)
                    .order_by(AuditEvent.id)
                )
            ],
        }


@router.get("/config")
def config() -> dict:
    return {
        "demo": settings.demo,
        "samples_enabled": settings.enable_sample_data,
        "agent_model": settings.gemini_agent_model,
        "live_model": settings.gemini_live_model,
    }


@router.get("/pos")
def pos() -> dict:
    with SessionLocal() as db:
        return {
            "purchase_orders": [
                {**serialize(p), "vendor": serialize(db.get(Vendor, p.vendor_id))}
                for p in db.scalars(
                    select(PurchaseOrder).where(PurchaseOrder.status == "OPEN")
                )
            ],
            "skus": [serialize(s) for s in db.scalars(select(SKU))],
        }


@router.post("/sessions")
def create_session(body: NewSession) -> dict:
    with SessionLocal.begin() as db:
        po = db.get(PurchaseOrder, body.po_id)
        if not po or po.status != "OPEN":
            raise HTTPException(404, "Open PO not found")
        session = ReceivingSession(id=str(uuid4()), po_id=po.id, data={})
        db.add(session)
        db.flush()
        audit(db, session.id, "SESSION_CREATED", "supervisor", {}, {"po_id": po.id})
        sid = session.id
    return snapshot(sid)


@router.get("/sessions")
def sessions() -> list[dict]:
    with SessionLocal() as db:
        ids = list(
            db.scalars(
                select(ReceivingSession.id).order_by(ReceivingSession.created_at.desc())
            )
        )
    return [snapshot(sid) for sid in ids]


@router.get("/sessions/{sid}")
def session_detail(sid: str) -> dict:
    return snapshot(sid)


async def store_image(
    file: UploadFile | None, use_demo: bool, name: str
) -> tuple[str, str]:
    if use_demo:
        if not settings.enable_sample_data:
            raise HTTPException(404, "Sample evidence is disabled")
        return str(ROOT / "demo_assets" / name), f"/assets-evidence/demo/{name}"
    if file is None:
        raise HTTPException(422, "Attach an image or select use_demo")
    if settings.demo:
        raise HTTPException(
            409,
            "Add Gemini credentials for real image analysis; local replay uses labeled sample assets",
        )
    raw = await file.read(12 * 1024 * 1024 + 1)
    if len(raw) > 12 * 1024 * 1024:
        raise HTTPException(413, "Image exceeds 12 MB")
    try:
        with Image.open(io.BytesIO(raw)) as image:
            image.verify()
        # Keep the original bytes for the evidence hash; infer MIME later from the image.
        with Image.open(io.BytesIO(raw)) as image:
            if image.format not in ("PNG", "JPEG", "WEBP"):
                raise HTTPException(415, "Use PNG, JPEG or WebP")
            extension = {"PNG": ".png", "JPEG": ".jpg", "WEBP": ".webp"}[image.format]
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError):
        raise HTTPException(415, "Invalid image")
    directory = ROOT / "uploads"
    directory.mkdir(exist_ok=True)
    path = directory / (uuid4().hex + extension)
    path.write_bytes(raw)
    with SessionLocal.begin() as db:
        db.add(
            EvidenceBlob(
                id=path.name,
                content=raw,
                mime_type={
                    "PNG": "image/png",
                    "JPEG": "image/jpeg",
                    "WEBP": "image/webp",
                }[image.format],
            )
        )
    return str(path), f"/assets-evidence/uploads/{path.name}"


@router.post("/sessions/{sid}/invoice")
async def invoice(
    sid: str,
    file: UploadFile | None = File(None),
    use_demo: bool = Form(False),
    balance_demo: bool = Form(False),
) -> dict:
    with SessionLocal() as db:
        session = get_session(db, sid)
        require_state(session, "INTAKE")
        sample_name = (
            "sharma_invoice_9060_dated.png"
            if session.po_id == "PO-2026-8860"
            else "sharma_invoice_9042.png"
        )
        if balance_demo:
            po = db.get(PurchaseOrder, session.po_id)
            balance = [
                (row["sku"], Decimal(row["remaining"]))
                for row in open_po_lines(po.lines)
            ]
            if (
                not use_demo
                or po.id != "PO-2026-8860"
                or balance != [("SKU-OIL-1L-CTN", Decimal(2))]
            ):
                raise HTTPException(
                    409,
                    "The balance sample requires two outstanding 1L oil cartons on PO-2026-8860",
                )
            sample_name = "sharma_invoice_9061_dated.png"
    path, url = await store_image(file, use_demo, sample_name)
    with SessionLocal.begin() as db:
        session = get_session(db, sid)
        require_state(session, "INTAKE")
        session.data = {
            **session.data,
            "invoice_path": path,
            "invoice_url": url,
            "invoice_is_demo": use_demo,
            "invoice_is_balance_demo": balance_demo,
        }
    await ReceivingTools(sid).invoke("extract_invoice_vision", {"session_id": sid})
    return snapshot(sid)


@router.patch("/sessions/{sid}/invoice/verify")
async def verify(sid: str, body: Verify) -> dict:
    with SessionLocal.begin() as db:
        session = lock_receiving_session(db, sid)
        require_state(session, "INVOICE_EXTRACTED", "VOICE_CLARIFICATION_NEEDED")
        before = copy.deepcopy(session.data["invoice"])
        after = copy.deepcopy(before)
        after["invoice_date"] = after.get("invoice_date") or missing_invoice_date()
        known = dict(fields(after))
        if set(body.fields) - set(known):
            raise HTTPException(422, "Unknown invoice field path")
        for key, value in body.fields.items():
            field = known[key]
            if key.endswith("pack_size"):
                try:
                    field["value"] = int(value)
                except ValueError:
                    raise HTTPException(422, "Pack size must be an integer")
            else:
                field["value"] = value
            field["human_verified"] = True
        try:
            ExtractedInvoiceSchema.model_validate(after)
        except ValueError as exc:
            raise HTTPException(422, str(exc))
        check_invoice_reference(db, session, after)
        unverified = [
            key
            for key, field in fields(after)
            if field["confidence"] < 0.85 and not field.get("human_verified")
        ]
        # Confidence remains model confidence; verification never fabricates a new score.
        session.data = {
            **session.data,
            "invoice": after,
            "flagged_fields": unverified,
            "invoice_verified": not unverified,
        }
        session.data = {**session.data, "pending_voice_counts": None}
        audit(db, sid, "INVOICE_HUMAN_VERIFIED", body.actor, before, after)
    await hub.broadcast(sid, {"type": "state_changed"})
    return snapshot(sid)


@router.post("/sessions/{sid}/damage-photo")
async def damage(
    sid: str,
    file: UploadFile | None = File(None),
    use_demo: bool = Form(False),
    claimed_damaged_qty: int = Form(4, ge=0),
    sku: str = Form(""),
) -> dict:
    with SessionLocal() as db:
        require_state(
            get_session(db, sid),
            "INTAKE",
            "INVOICE_EXTRACTED",
            "VOICE_CLARIFICATION_NEEDED",
        )
    path, url = await store_image(file, use_demo, "damaged_carton_sample.png")
    with SessionLocal.begin() as db:
        session = get_session(db, sid)
        po = db.get(PurchaseOrder, session.po_id)
        damage_sku = (
            sku or session.data.get("proposal", {}).get("sku") or po.lines[0]["sku"]
        )
        if damage_sku not in {line["sku"] for line in po.lines}:
            raise HTTPException(422, "Damage SKU is not on this PO")
        session.data = {
            **session.data,
            "damage_path": path,
            "damage_sku": damage_sku,
            "damage_url": url,
            "damage_is_demo": use_demo,
        }
    await ReceivingTools(sid).invoke(
        "inspect_damage_evidence",
        {"session_id": sid, "claimed_damaged_qty": claimed_damaged_qty},
    )
    return snapshot(sid)


@router.post("/sessions/{sid}/voice-turn")
async def voice_turn(
    sid: str, transcript: str = Form(""), file: UploadFile | None = File(None)
) -> dict:
    raw = await file.read(10 * 1024 * 1024 + 1) if file else None
    if raw and len(raw) > 10 * 1024 * 1024:
        raise HTTPException(413, "Audio exceeds 10 MB")
    if not transcript and not raw:
        raise HTTPException(422, "Transcript or audio required")
    result = await VaaniSetuCoordinator(sid).turn(
        transcript,
        raw,
        file.content_type if file and file.content_type else "audio/webm",
    )
    await hub.broadcast(sid, {"type": "state_changed"})
    return {**result, "session": snapshot(sid)}


@router.post("/sessions/{sid}/stage-voice-confirmation")
async def stage_voice(sid: str, body: Confirm) -> dict:
    from backend.services import reconcile_receipt, require_count_revision

    counts = [row.model_dump(mode="json") for row in body.counts]
    with SessionLocal.begin() as db:
        session = lock_receiving_session(db, sid)
        require_state(session, "VOICE_CLARIFICATION_NEEDED")
        require_count_revision(session, body.count_revision)
        if not session.data.get("invoice_verified"):
            raise HTTPException(409, "Verify invoice before staging voice confirmation")
        po = db.get(PurchaseOrder, session.po_id)
        reconcile_receipt(db, session, po, counts)
        session.data = {
            **session.data,
            "pending_voice_counts": counts,
            "voice_stage_revision": session.data.get("voice_stage_revision", 0) + 1,
        }
        audit(db, sid, "VOICE_CONFIRMATION_STAGED", body.actor, {}, {"counts": counts})
    await ReceivingTools(sid).trace(
        "HITL GATE",
        "voice_confirmation_staged",
        {
            "counts": counts,
            "prompt": "Say Haan, confirm karo to confirm these exact counts",
        },
    )
    return snapshot(sid)


@router.post("/sessions/{sid}/confirm-breakdown")
async def confirm(sid: str, body: Confirm) -> dict:
    from backend.services import confirm_counts

    confirm_counts(
        sid,
        [row.model_dump(mode="json") for row in body.counts],
        body.actor,
        count_revision=body.count_revision,
    )
    await ReceivingTools(sid).invoke("run_3way_reconciliation", {"session_id": sid})
    return snapshot(sid)


@router.post("/sessions/{sid}/approve-and-commit")
async def approve(
    sid: str, body: Approve, x_idempotency_key: str = Header(...)
) -> dict:
    return await ReceivingTools(sid).invoke(
        "commit_grn_and_claim_idempotent",
        {
            "session_id": sid,
            "idempotency_key": x_idempotency_key,
            "approved_by": body.approved_by,
        },
        allow_commit=True,
    )


@router.get("/claims/{claim_id}/dispatch")
async def claim_dispatch(claim_id: str) -> dict:
    with SessionLocal() as db:
        claim = db.get(Claim, claim_id)
        if not claim:
            raise HTTPException(404, "Claim not found")
        sid = claim.session_id
    return await ReceivingTools(sid).invoke(
        "build_vendor_dispatch_and_erp_payload", {"claim_id": claim_id}
    )


@router.get("/claims/{claim_id}/packet", response_class=HTMLResponse)
def packet(claim_id: str) -> str:
    from backend.services import dispatch

    return dispatch(claim_id)["printable_html"]


@router.patch("/claims/{claim_id}/status")
async def claim_status(claim_id: str, body: ClaimStatus) -> dict:
    with SessionLocal.begin() as db:
        claim = lock_claim(db, claim_id)
        if body.status == "CREDIT_NOTE_SETTLED":
            raise HTTPException(
                409, "Record a credit-note reference and amount to settle this claim"
            )
        allowed = {
            "DRAFT": {"SENT_TO_VENDOR"},
            "SENT_TO_VENDOR": {"VENDOR_DISPUTED"},
            "VENDOR_DISPUTED": {"SENT_TO_VENDOR"},
            "ACCEPTED_BY_VENDOR": {"VENDOR_DISPUTED"},
            "CREDIT_NOTE_SETTLED": set(),
        }
        if body.status not in allowed[claim.status]:
            raise HTTPException(409, "Invalid vendor resolution transition")
        session = get_session(db, claim.session_id)
        audit(
            db,
            session.id,
            "CLAIM_STATUS_CHANGED",
            body.actor,
            {"status": claim.status},
            {"status": body.status},
        )
        claim.status = body.status
        if session.state == "COMMITTED_GRN_AND_CLAIM":
            transition(db, session, "VENDOR_DISPATCHED", body.actor)
        result = serialize(claim)
    await hub.broadcast(session.id, {"type": "state_changed"})
    return result


def lock_claim(db, claim_id: str) -> Claim:
    if db.bind.dialect.name == "sqlite":
        db.connection().exec_driver_sql("BEGIN IMMEDIATE")
    claim = db.scalar(select(Claim).where(Claim.id == claim_id).with_for_update())
    if not claim:
        raise HTTPException(404, "Claim not found")
    return claim


def claim_accounting(claim: Claim, notes: list[ClaimCreditNote]) -> dict:
    credited = sum((note.amount for note in notes), Decimal("0"))
    remaining = (
        Decimal("0")
        if claim.status == "CREDIT_NOTE_SETTLED"
        else claim.total - credited
    )
    return {
        **serialize(claim),
        "credited_amount": money(credited),
        "remaining_amount": money(remaining),
        "credit_notes": [
            {
                key: value
                for key, value in serialize(note).items()
                if key in {"reference", "amount", "actor", "created_at"}
            }
            for note in notes
        ],
    }


@router.post("/claims/{claim_id}/credit-notes")
async def record_credit_note(claim_id: str, body: RecordCreditNote) -> dict:
    reference = body.reference.strip()
    actor = body.actor.strip()
    key = reference_key(reference)
    if not key or not actor:
        raise HTTPException(422, "Enter the credit-note reference and accountant name")
    with SessionLocal.begin() as db:
        claim = lock_claim(db, claim_id)
        session = get_session(db, claim.session_id)
        vendor_id = db.get(PurchaseOrder, session.po_id).vendor_id
        notes = list(
            db.scalars(
                select(ClaimCreditNote)
                .where(ClaimCreditNote.claim_id == claim.id)
                .order_by(ClaimCreditNote.created_at)
            )
        )
        prior = db.get(ClaimCreditNote, (vendor_id, key))
        if prior:
            if prior.claim_id == claim_id and prior.amount == body.amount:
                return {**claim_accounting(claim, notes), "idempotent_replay": True}
            raise HTTPException(
                409, "This supplier credit-note reference is already recorded"
            )
        if claim.status not in {
            "SENT_TO_VENDOR",
            "ACCEPTED_BY_VENDOR",
            "VENDOR_DISPUTED",
        }:
            raise HTTPException(
                409, "Only an open claim sent to the vendor can receive a credit note"
            )
        before = claim_accounting(claim, notes)
        outstanding = Decimal(before["remaining_amount"])
        if body.amount > outstanding:
            raise HTTPException(
                409, "Credit note exceeds the outstanding claim balance"
            )
        note = ClaimCreditNote(
            vendor_id=vendor_id,
            reference_key=key,
            claim_id=claim_id,
            reference=reference,
            amount=body.amount,
            actor=actor,
        )
        db.add(note)
        try:
            db.flush()
        except IntegrityError as exc:
            raise HTTPException(
                409, "This supplier credit-note reference is already recorded"
            ) from exc
        if body.amount == outstanding:
            claim.status = "CREDIT_NOTE_SETTLED"
            transition(db, session, "RESOLVED", actor)
        result = claim_accounting(claim, [*notes, note])
        audit(
            db,
            session.id,
            "CREDIT_NOTE_RECORDED",
            actor,
            {
                "remaining_amount": before["remaining_amount"],
                "status": before["status"],
            },
            {
                "reference": reference,
                "amount": money(body.amount),
                "remaining_amount": result["remaining_amount"],
                "status": result["status"],
            },
        )
        sid = session.id
    await hub.broadcast(sid, {"type": "state_changed"})
    return {**result, "idempotent_replay": False}


@router.get("/dashboard/metrics")
def metrics() -> dict:
    with SessionLocal() as db:
        notes_by_claim: dict[str, list[ClaimCreditNote]] = {}
        for note in db.scalars(
            select(ClaimCreditNote).order_by(ClaimCreditNote.created_at)
        ):
            notes_by_claim.setdefault(note.claim_id, []).append(note)
        previously_received = (
            select(ReceivingSession.id)
            .join(IdempotencyKey, IdempotencyKey.session_id == ReceivingSession.id)
            .where(ReceivingSession.po_id == PurchaseOrder.id)
            .exists()
        )
        open_orders = db.execute(
            select(PurchaseOrder, Vendor.name)
            .join(Vendor)
            .where(PurchaseOrder.status == "OPEN", previously_received)
            .order_by(PurchaseOrder.id)
        )
        backorders = [
            {"po_id": po.id, "vendor": vendor, "lines": open_po_lines(po.lines)}
            for po, vendor in open_orders
        ]
        return {
            "total_discrepancy_value": money(
                db.scalar(select(func.sum(Claim.total))) or Decimal("0")
            ),
            "quarantined_units": str(
                db.scalar(select(func.sum(SKU.quarantine))) or Decimal("0")
            ),
            "open_claims": db.scalar(
                select(func.count())
                .select_from(Claim)
                .where(Claim.status != "CREDIT_NOTE_SETTLED")
            ),
            "audit_event_count": db.scalar(
                select(func.count()).select_from(AuditEvent)
            ),
            "idempotent_commits": db.scalar(
                select(func.count()).select_from(IdempotencyKey)
            ),
            "claims": [
                claim_accounting(c, notes_by_claim.get(c.id, []))
                for c in db.scalars(select(Claim))
            ],
            "backorders": backorders,
            "audit": [
                serialize(a)
                for a in db.scalars(
                    select(AuditEvent).order_by(AuditEvent.id.desc()).limit(500)
                )
            ],
            "inventory": [serialize(s) for s in db.scalars(select(SKU))],
        }
