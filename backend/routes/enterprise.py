"""Read-only receipt review for the registered Gemini Enterprise agent."""

from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Response
from google.auth.exceptions import GoogleAuthError
from google.auth.transport.requests import Request
from google.oauth2 import id_token
from sqlalchemy import func, select

from backend.assurance import receipt_hash
from backend.config import settings
from backend.database import SessionLocal
from backend.mission import mission_snapshot
from backend.models import (
    Claim,
    ClaimCreditNote,
    IdempotencyKey,
    PurchaseOrder,
    ReceivingSession,
)
from backend.services import get_session, money, open_po_lines


def require_enterprise_identity(authorization: str = Header("")) -> None:
    audience = settings.enterprise_agent_audience
    service_account = settings.enterprise_agent_service_account
    if not audience or not service_account:
        raise HTTPException(404, "Enterprise review is unavailable")

    scheme, _, token = authorization.partition(" ")
    if scheme.lower() != "bearer" or not token:
        raise HTTPException(401, "An Enterprise agent ID token is required")
    try:
        identity = id_token.verify_oauth2_token(token, Request(), audience=audience)
    except (ValueError, GoogleAuthError) as exc:
        raise HTTPException(
            401, "Enterprise agent ID token could not be verified"
        ) from exc
    if (
        identity.get("email") != service_account
        or identity.get("email_verified") is not True
    ):
        raise HTTPException(403, "This identity cannot review receipts")


router = APIRouter(
    prefix="/api/enterprise/receipts",
    dependencies=[Depends(require_enterprise_identity)],
)


def receipt_scope():
    is_sample = ReceivingSession.data["invoice_is_demo"].as_boolean()
    return (
        is_sample.is_(True) if settings.enable_sample_data else is_sample.is_not(True)
    )


@router.get("/exceptions")
def open_receipt_exceptions(response: Response) -> dict:
    response.headers["Cache-Control"] = "no-store"
    with SessionLocal() as db:
        sessions = db.scalars(
            select(ReceivingSession)
            .where(
                receipt_scope(),
                (
                    (ReceivingSession.state == "PENDING_MANAGER_APPROVAL")
                    | (
                        (ReceivingSession.state == "VOICE_CLARIFICATION_NEEDED")
                        & ReceivingSession.data["damage_check"][
                            "requires_clarification"
                        ]
                        .as_boolean()
                        .is_(True)
                    )
                ),
            )
            .order_by(ReceivingSession.created_at, ReceivingSession.id)
            .limit(21)
        ).all()
        exceptions = []
        for session in sessions[:20]:
            data = session.data
            driver = data.get("driver_attestation") or {}
            if data.get("damage_check", {}).get("requires_clarification"):
                owner, reason = (
                    "Dock supervisor",
                    "Clarify the photo and dock damage count mismatch",
                )
            elif data.get("reconciliation", {}).get("blocking_pack_mismatch"):
                owner, reason = "Dock supervisor", "Correct the SKU or pack mismatch"
            elif driver.get("snapshot_hash") != receipt_hash(session):
                owner, reason = "Driver", "Co-sign the current receipt"
            else:
                owner, reason = (
                    "Operations manager",
                    "Review the reconciliation and approve the receipt",
                )
            exceptions.append(
                {
                    "session_id": session.id,
                    "purchase_order": session.po_id,
                    "receipt_state": session.state,
                    "next_owner": owner,
                    "reason": reason,
                    "dock_url": f"{settings.enterprise_agent_audience.rstrip('/')}/?session={session.id}",
                }
            )
        credits = (
            select(
                ClaimCreditNote.claim_id,
                func.sum(ClaimCreditNote.amount).label("credited"),
            )
            .group_by(ClaimCreditNote.claim_id)
            .subquery()
        )
        open_credits = db.execute(
            select(Claim, ReceivingSession, credits.c.credited)
            .join(ReceivingSession, Claim.session_id == ReceivingSession.id)
            .join(credits, credits.c.claim_id == Claim.id)
            .where(
                Claim.status != "CREDIT_NOTE_SETTLED",
                Claim.total > credits.c.credited,
                receipt_scope(),
            )
            .order_by(ReceivingSession.created_at, ReceivingSession.id)
            .limit(21)
        ).all()
        for claim, session, credited in open_credits[:20]:
            exceptions.append(
                {
                    "session_id": session.id,
                    "purchase_order": session.po_id,
                    "receipt_state": session.state,
                    "next_owner": "Accountant",
                    "reason": "Follow up on the outstanding credit-note balance",
                    "claim_id": claim.id,
                    "remaining_amount": money(claim.total - credited),
                    "dock_url": f"{settings.enterprise_agent_audience.rstrip('/')}/?session={session.id}&view=ledger",
                }
            )
        return {
            "exceptions": exceptions,
            "has_more": len(sessions) > 20 or len(open_credits) > 20,
        }


@router.get("/backorders")
def receiving_backorders(response: Response) -> dict:
    response.headers["Cache-Control"] = "no-store"
    with SessionLocal() as db:
        sample_receipts = (
            select(
                ReceivingSession.po_id,
                func.max(ReceivingSession.id).label("session_id"),
            )
            .join(IdempotencyKey, IdempotencyKey.session_id == ReceivingSession.id)
            .where(receipt_scope())
            .group_by(ReceivingSession.po_id)
            .subquery()
        )
        rows = db.execute(
            select(PurchaseOrder, sample_receipts.c.session_id)
            .join(sample_receipts, sample_receipts.c.po_id == PurchaseOrder.id)
            .where(PurchaseOrder.status == "OPEN")
            .order_by(PurchaseOrder.id)
            .limit(21)
        ).all()
        return {
            "backorders": [
                {
                    "purchase_order": po.id,
                    "outstanding": [
                        {"sku": line["sku"], "cartons_due": line["remaining"]}
                        for line in open_po_lines(po.lines)
                    ],
                    "dock_url": f"{settings.enterprise_agent_audience.rstrip('/')}/?session={sid}&view=ledger",
                }
                for po, sid in rows[:20]
            ],
            "has_more": len(rows) > 20,
        }


@router.get("/{session_id}")
def review_receipt(session_id: UUID, response: Response) -> dict:
    with SessionLocal() as db:
        session = get_session(db, str(session_id))
        if bool(session.data.get("invoice_is_demo")) != settings.enable_sample_data:
            raise HTTPException(404, "Receipt not found in this workspace")
        po = db.get(PurchaseOrder, session.po_id)
        claim = db.scalar(select(Claim).where(Claim.session_id == session.id))
        mission = mission_snapshot(session, po)
        match = claim.data if claim else session.data.get("reconciliation")
        response.headers["Cache-Control"] = "no-store"
        return {
            "session_id": session.id,
            "purchase_order": po.id,
            "receipt_state": session.state,
            "pending_skus": mission["pending_skus"],
            "required_checks": mission["gates"],
            "claim_review": match,
            "grn_id": session.data.get("commit", {}).get("grn_id"),
            "claim_id": claim.id if claim else None,
            "claim_status": claim.status if claim else None,
        }
