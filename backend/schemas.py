from decimal import Decimal
from typing import Generic, TypeVar, Literal
from pydantic import BaseModel, Field, ConfigDict, field_validator

T = TypeVar("T")


class VisionField(BaseModel, Generic[T]):
    value: T
    confidence: float = Field(ge=0, le=1)
    bbox: list[int] = Field(min_length=4, max_length=4)

    @field_validator("bbox")
    @classmethod
    def normalized_box(cls, value: list[int]) -> list[int]:
        if (
            any(v < 0 or v > 1000 for v in value)
            or value[0] > value[2]
            or value[1] > value[3]
        ):
            raise ValueError("Bounding box must be ordered and normalized 0..1000")
        return value


class InvoiceLine(BaseModel):
    sku: VisionField[str]
    quantity: VisionField[Decimal]
    unit_rate: VisionField[Decimal]
    uom: VisionField[str]
    pack_size: VisionField[int]

    @field_validator("quantity", "unit_rate", mode="before")
    @classmethod
    def decimal_values(cls, value):
        if isinstance(value, dict) and isinstance(value.get("value"), float):
            raise ValueError("Invoice currency and quantities must be decimal strings")
        return value


class ExtractedInvoiceSchema(BaseModel):
    invoice_number: VisionField[str]
    invoice_date: VisionField[str] | None = None
    vendor_name: VisionField[str]
    gstin: VisionField[str]
    lot_number: VisionField[str]
    line_items: list[InvoiceLine]


def missing_invoice_date() -> dict:
    return {"value": "", "confidence": 0, "bbox": [0, 0, 0, 0]}


class DamageSchema(BaseModel):
    damage_type: Literal[
        "WATER_DAMAGE", "CRUSHED_CORNER", "TORN_SEAL", "WRONG_PACK_SIZE"
    ]
    severity: str
    visible_cartons_estimate: int = Field(ge=0)
    visual_audit_summary: str
    damaged_visible: int = Field(ge=0)
    disposition: Literal["SELLABLE", "REWORK_REQUIRED", "UNSELLABLE", "UNCERTAIN"]
    observation_confidence: float = Field(ge=0, le=1)


class DamageClarification(BaseModel):
    actor: str = Field(min_length=1, max_length=100)
    explanation: str = Field(min_length=15, max_length=2000)


class DriverSign(BaseModel):
    driver_name: str = Field(min_length=2, max_length=100)
    snapshot_hash: str = Field(pattern=r"^[a-f0-9]{64}$")
    method: Literal["SIGNATURE", "VOICE"]
    signature_png: str = Field(default="", max_length=500000)
    voice_transcript: str = Field(default="", max_length=1000)
    consent: Literal[True]


class VendorDecision(BaseModel):
    decision: Literal["ACCEPT", "DISPUTE"]
    respondent_name: str = Field(min_length=2, max_length=100)
    note: str = Field(default="", max_length=2000)
    consent: Literal[True]


class NewSession(BaseModel):
    po_id: str = "PO-2026-8841"


class Count(BaseModel):
    model_config = ConfigDict(extra="forbid")
    sku: str
    accepted: Decimal = Field(ge=0)
    damaged: Decimal = Field(ge=0)
    short: Decimal = Field(ge=0)

    @field_validator("accepted", "damaged", "short", mode="before")
    @classmethod
    def no_float(cls, value):
        if isinstance(value, float):
            raise ValueError("Use decimal strings or integers, never float")
        return value


class Confirm(BaseModel):
    actor: str = Field(min_length=1)
    counts: list[Count]
    count_revision: int | None = Field(default=None, ge=0)


class Approve(BaseModel):
    approved_by: str = Field(min_length=1)


class Verify(BaseModel):
    actor: str = Field(min_length=1)
    fields: dict[str, str]


class ClaimStatus(BaseModel):
    status: Literal["SENT_TO_VENDOR", "VENDOR_DISPUTED", "CREDIT_NOTE_SETTLED"]
    actor: str = Field(min_length=1)


class RecordCreditNote(BaseModel):
    reference: str = Field(min_length=1, max_length=100)
    amount: Decimal = Field(gt=0, max_digits=16, decimal_places=2)
    actor: str = Field(min_length=1, max_length=100)
