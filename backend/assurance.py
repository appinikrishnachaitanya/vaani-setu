import base64
import hashlib
import io
import json
from decimal import Decimal
from uuid import uuid4
from fastapi import HTTPException
from PIL import Image
from sqlalchemy import select
from backend.database import SessionLocal
from backend.models import ReceivingSession, DriverAttestation, EvidenceBlob, utcnow
from backend.schemas import DriverSign
from backend.services import audit, require_state


def receipt_payload(session: ReceivingSession) -> dict:
    return {
        "session_id": session.id,
        "po_id": session.po_id,
        "invoice": session.data.get("invoice"),
        "counts": sorted(session.data.get("counts", []), key=lambda row: row["sku"]),
        "evidence_hashes": sorted(
            e["sha256"] for e in session.data.get("evidence", [])
        ),
        "damage_check": session.data.get("damage_check"),
    }


def receipt_hash(session: ReceivingSession) -> str:
    return hashlib.sha256(
        json.dumps(
            receipt_payload(session), sort_keys=True, separators=(",", ":")
        ).encode()
    ).hexdigest()


def check_damage(data: dict, counts: list[dict] | None = None) -> dict:
    rows = (
        counts
        if counts is not None
        else data.get("counts")
        or list(data.get("proposals", {}).values())
        or ([data["proposal"]] if data.get("proposal") else [])
    )
    evidence = data.get("evidence", [])
    checked = []
    for row in rows:
        claimed = int(Decimal(str(row["damaged"])))
        matching = [
            e for e in evidence if e.get("sku") == row["sku"] or not e.get("sku")
        ]
        # Do not sum photos: multiple views may show the same carton.
        visible = max((e.get("damaged_visible", 0) for e in matching), default=0)
        confident = (
            bool(matching)
            and max(
                (
                    e.get("observation_confidence", 0)
                    for e in matching
                    if e.get("damaged_visible", 0) == visible
                ),
                default=0,
            )
            >= 0.85
        )
        match = claimed == visible and confident
        if claimed or visible:
            checked.append(
                {
                    "sku": row["sku"],
                    "claimed_damaged": claimed,
                    "damaged_visible": visible,
                    "matches_voice": match,
                    "requires_clarification": not match,
                    "reason": "A photograph establishes visible damage, not necessarily the total damaged count.",
                }
            )
    checked.sort(key=lambda row: row["sku"])
    fingerprint = hashlib.sha256(
        json.dumps(
            {"rows": checked, "hashes": sorted(e["sha256"] for e in evidence)},
            sort_keys=True,
        ).encode()
    ).hexdigest()
    old = data.get("damage_check", {})
    clarification = (
        old.get("clarification") if old.get("fingerprint") == fingerprint else None
    )
    unresolved = (
        any(row["requires_clarification"] for row in checked) and not clarification
    )
    return {
        "lines": checked,
        "fingerprint": fingerprint,
        "matches_voice": bool(checked) and all(row["matches_voice"] for row in checked),
        "requires_clarification": unresolved,
        "clarification": clarification,
    }


def attest(
    sid: str,
    body: DriverSign,
    voice_audio: bytes | None = None,
    voice_mime: str = "audio/webm",
) -> dict:
    with SessionLocal.begin() as db:
        if db.bind.dialect.name == "sqlite":
            db.connection().exec_driver_sql("BEGIN IMMEDIATE")
        session = db.scalar(
            select(ReceivingSession).where(ReceivingSession.id == sid).with_for_update()
        )
        if not session:
            raise HTTPException(404, "Receiving session not found")
        require_state(session, "PENDING_MANAGER_APPROVAL")
        if session.data.get("damage_check", {}).get("requires_clarification"):
            raise HTTPException(
                409, "Clarify the damage evidence mismatch before driver attestation"
            )
        if receipt_hash(session) != body.snapshot_hash:
            raise HTTPException(
                409, "Receipt changed; review the latest counts before signing"
            )
        if db.get(DriverAttestation, sid):
            raise HTTPException(409, "This receipt already has a driver attestation")
        artifact = None
        transcript = ""
        if body.method == "SIGNATURE":
            try:
                prefix, encoded = body.signature_png.split(",", 1)
                if prefix != "data:image/png;base64":
                    raise ValueError("Use a PNG signature")
                raw = base64.b64decode(encoded, validate=True)
                with Image.open(io.BytesIO(raw)) as image:
                    if (
                        image.format != "PNG"
                        or image.width > 2000
                        or image.height > 1000
                    ):
                        raise ValueError("Invalid signature dimensions")
                    image.load()
                    # A transparent/solid blank canvas is not an attestation stroke.
                    if (
                        len(
                            image.convert("RGB").getcolors(image.width * image.height)
                            or []
                        )
                        < 2
                    ):
                        raise ValueError("Draw your signature first")
            except (ValueError, OSError) as exc:
                raise HTTPException(422, str(exc))
            artifact = uuid4().hex + ".png"
            evidence_hash = hashlib.sha256(raw).hexdigest()
            db.add(EvidenceBlob(id=artifact, content=raw, mime_type="image/png"))
        else:
            # Text is an explicitly labeled declaration, not identity verification or STT proof.
            transcript = body.voice_transcript.strip()
            from backend.services import explicit_voice_confirmation

            if not explicit_voice_confirmation(transcript):
                raise HTTPException(
                    422,
                    "Driver must explicitly declare Haan, confirm karo / Yes confirm",
                )
            evidence_hash = hashlib.sha256(
                voice_audio or transcript.encode()
            ).hexdigest()
            if voice_audio:
                artifact = uuid4().hex + ".webm"
                db.add(
                    EvidenceBlob(id=artifact, content=voice_audio, mime_type=voice_mime)
                )
        db.flush()  # Persist the artifact before its attestation foreign key.
        record = {
            "driver_name": body.driver_name.strip(),
            "method": body.method,
            "snapshot_hash": body.snapshot_hash,
            "evidence_hash": evidence_hash,
            "artifact_url": f"/assets-evidence/uploads/{artifact}"
            if artifact
            else None,
            "declaration": transcript,
            "counts": session.data["counts"],
            "timestamp": utcnow().isoformat(),
            "assurance": "Recorded acknowledgment; identity and legal enforceability are not guaranteed.",
        }
        db.add(
            DriverAttestation(
                session_id=sid,
                driver_name=body.driver_name.strip(),
                method=body.method,
                snapshot_hash=body.snapshot_hash,
                evidence_hash=evidence_hash,
                artifact_id=artifact,
                data=record,
            )
        )
        session.data = {**session.data, "driver_attestation": record}
        audit(db, sid, "DRIVER_CO_SIGNED", body.driver_name.strip(), {}, record)
    return record
