from datetime import datetime, timezone
from decimal import Decimal
from sqlalchemy import String, JSON, Numeric, ForeignKey, DateTime, LargeBinary
from sqlalchemy.orm import Mapped, mapped_column
from backend.database import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Vendor(Base):
    __tablename__ = "vendors"
    id: Mapped[str] = mapped_column(String, primary_key=True)
    name: Mapped[str]
    gstin: Mapped[str]
    city: Mapped[str]
    whatsapp: Mapped[str]


class SKU(Base):
    __tablename__ = "skus"
    id: Mapped[str] = mapped_column(String, primary_key=True)
    name: Mapped[str]
    base_uom: Mapped[str]
    pack_size: Mapped[int]
    inner_uom: Mapped[str]
    weight_kg: Mapped[Decimal] = mapped_column(Numeric(14, 3))
    sellable: Mapped[Decimal] = mapped_column(Numeric(14, 3), default=Decimal("0"))
    quarantine: Mapped[Decimal] = mapped_column(Numeric(14, 3), default=Decimal("0"))


class PurchaseOrder(Base):
    __tablename__ = "purchase_orders"
    id: Mapped[str] = mapped_column(String, primary_key=True)
    vendor_id: Mapped[str] = mapped_column(ForeignKey("vendors.id"))
    status: Mapped[str] = mapped_column(default="OPEN")
    lines: Mapped[list] = mapped_column(JSON)


class ReceivingSession(Base):
    __tablename__ = "receiving_sessions"
    id: Mapped[str] = mapped_column(String, primary_key=True)
    po_id: Mapped[str] = mapped_column(ForeignKey("purchase_orders.id"))
    state: Mapped[str] = mapped_column(default="INTAKE")
    data: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow
    )


class AgentTrace(Base):
    __tablename__ = "agent_traces"
    id: Mapped[int] = mapped_column(primary_key=True)
    session_id: Mapped[str] = mapped_column(ForeignKey("receiving_sessions.id"))
    kind: Mapped[str]
    tool: Mapped[str]
    detail: Mapped[dict] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow
    )


class AuditEvent(Base):
    __tablename__ = "audit_events"
    id: Mapped[int] = mapped_column(primary_key=True)
    session_id: Mapped[str] = mapped_column(ForeignKey("receiving_sessions.id"))
    action: Mapped[str]
    actor: Mapped[str]
    before_json: Mapped[dict] = mapped_column(JSON)
    after_json: Mapped[dict] = mapped_column(JSON)
    previous_hash: Mapped[str]
    hash: Mapped[str]
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow
    )


class Claim(Base):
    __tablename__ = "claims"
    id: Mapped[str] = mapped_column(String, primary_key=True)
    session_id: Mapped[str] = mapped_column(
        ForeignKey("receiving_sessions.id"), unique=True
    )
    grn_id: Mapped[str] = mapped_column(unique=True)
    total: Mapped[Decimal] = mapped_column(Numeric(16, 2))
    status: Mapped[str] = mapped_column(default="DRAFT")
    data: Mapped[dict] = mapped_column(JSON)


class IdempotencyKey(Base):
    __tablename__ = "idempotency_keys"
    key: Mapped[str] = mapped_column(String, primary_key=True)
    session_id: Mapped[str] = mapped_column(
        ForeignKey("receiving_sessions.id"), unique=True
    )
    result: Mapped[dict] = mapped_column(JSON)


class ClaimCreditNote(Base):
    __tablename__ = "claim_credit_notes"
    vendor_id: Mapped[str] = mapped_column(ForeignKey("vendors.id"), primary_key=True)
    reference_key: Mapped[str] = mapped_column(String(300), primary_key=True)
    claim_id: Mapped[str] = mapped_column(ForeignKey("claims.id"), index=True)
    reference: Mapped[str]
    amount: Mapped[Decimal] = mapped_column(Numeric(16, 2))
    actor: Mapped[str]
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow
    )


class EvidenceBlob(Base):
    __tablename__ = "evidence_blobs"
    id: Mapped[str] = mapped_column(String, primary_key=True)
    content: Mapped[bytes] = mapped_column(LargeBinary)
    mime_type: Mapped[str]


class DriverAttestation(Base):
    __tablename__ = "driver_attestations"
    session_id: Mapped[str] = mapped_column(
        ForeignKey("receiving_sessions.id"), primary_key=True
    )
    driver_name: Mapped[str]
    method: Mapped[str]
    snapshot_hash: Mapped[str]
    evidence_hash: Mapped[str]
    artifact_id: Mapped[str | None] = mapped_column(
        ForeignKey("evidence_blobs.id"), nullable=True
    )
    data: Mapped[dict] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow
    )


class ClaimAccess(Base):
    __tablename__ = "claim_access_links"
    token_hash: Mapped[str] = mapped_column(String, primary_key=True)
    claim_id: Mapped[str] = mapped_column(ForeignKey("claims.id"), index=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    revoked: Mapped[bool] = mapped_column(default=False)
    decision: Mapped[str | None] = mapped_column(nullable=True)
    receipt: Mapped[dict] = mapped_column(JSON, default=dict)


# Application audit rows are append-only, including through SQLAlchemy bulk statements.
from sqlalchemy import event
from sqlalchemy.orm import Session


@event.listens_for(Session, "before_flush")
def immutable_audit(session: Session, _context, _instances) -> None:
    if any(
        isinstance(row, (AuditEvent, DriverAttestation))
        for row in session.deleted.union(session.dirty)
    ):
        raise ValueError("Audit events are immutable")
