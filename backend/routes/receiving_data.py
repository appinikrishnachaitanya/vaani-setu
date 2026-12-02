"""Operator import for actual suppliers, SKU packs and purchase orders."""

from decimal import Decimal
from typing import Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError

from backend.database import SessionLocal
from backend.models import SKU, PurchaseOrder, Vendor
from backend.services import reference_key

router = APIRouter(prefix="/api/receiving-data")


class ImportRow(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class SupplierRow(ImportRow):
    id: str = Field(min_length=1, max_length=80)
    name: str = Field(min_length=1, max_length=200)
    gstin: str = Field(pattern=r"^[A-Z0-9]{15}$")
    city: str = Field(default="", max_length=100)
    whatsapp: str = Field(default="", max_length=40)


class SkuRow(ImportRow):
    id: str = Field(min_length=1, max_length=100)
    name: str = Field(min_length=1, max_length=200)
    pack_size: int = Field(gt=0)
    base_uom: Literal["CARTON"] = "CARTON"
    inner_uom: str = Field(default="EACH", min_length=1, max_length=60)
    weight_kg: Decimal = Field(
        default=Decimal(0), ge=0, max_digits=14, decimal_places=3
    )


class OrderLine(ImportRow):
    sku: str = Field(min_length=1, max_length=100)
    quantity: int = Field(gt=0, le=10000000)
    unit_rate: Decimal = Field(ge=0, max_digits=14, decimal_places=2)


class OrderRow(ImportRow):
    id: str = Field(min_length=1, max_length=100)
    vendor_id: str = Field(min_length=1, max_length=80)
    lines: list[OrderLine] = Field(min_length=1, max_length=200)


class ReceivingImport(ImportRow):
    suppliers: list[SupplierRow] = Field(default_factory=list, max_length=200)
    skus: list[SkuRow] = Field(default_factory=list, max_length=2000)
    purchase_orders: list[OrderRow] = Field(min_length=1, max_length=200)


@router.post("/import")
def import_receiving_data(body: ReceivingImport) -> dict:
    groups = (body.suppliers, body.skus, body.purchase_orders)
    if any(len({row.id for row in rows}) != len(rows) for rows in groups):
        raise HTTPException(
            422, "Each supplier, SKU and purchase order ID may appear once per import"
        )
    created = {"suppliers": 0, "skus": 0, "purchase_orders": 0}
    try:
        with SessionLocal.begin() as db:
            if db.bind.dialect.name == "sqlite":
                db.connection().exec_driver_sql("BEGIN IMMEDIATE")
            elif db.bind.dialect.name == "postgresql":
                db.execute(text("LOCK TABLE vendors IN SHARE ROW EXCLUSIVE MODE"))
            suppliers = {
                reference_key(vendor.gstin): vendor.id
                for vendor in db.scalars(select(Vendor))
            }
            for counter, model, rows in (
                ("suppliers", Vendor, body.suppliers),
                ("skus", SKU, body.skus),
            ):
                for row in rows:
                    values = row.model_dump()
                    current = db.get(model, row.id)
                    if current:
                        if any(
                            getattr(current, field) != value
                            for field, value in values.items()
                        ):
                            raise HTTPException(
                                409,
                                f"Existing {model.__name__} {row.id} differs from the import",
                            )
                        continue
                    if model is Vendor:
                        gstin = reference_key(row.gstin)
                        if gstin in suppliers:
                            raise HTTPException(
                                409, "A supplier with this GSTIN already exists"
                            )
                        suppliers[gstin] = row.id
                    db.add(model(**values))
                    created[counter] += 1
            db.flush()
            for row in body.purchase_orders:
                if not db.get(Vendor, row.vendor_id):
                    raise HTTPException(
                        422, f"Unknown supplier {row.vendor_id} on {row.id}"
                    )
                lines = {
                    line.sku: (Decimal(line.quantity), line.unit_rate)
                    for line in row.lines
                }
                if len(lines) != len(row.lines) or any(
                    not db.get(SKU, sku) for sku in lines
                ):
                    raise HTTPException(
                        422, f"PO {row.id} must reference known SKUs once each"
                    )
                current = db.get(PurchaseOrder, row.id)
                if current:
                    original = {
                        line["sku"]: (
                            Decimal(line["quantity"]),
                            Decimal(line["unit_rate"]),
                        )
                        for line in current.lines
                    }
                    if current.vendor_id != row.vendor_id or original != lines:
                        raise HTTPException(
                            409, f"Existing PO {row.id} differs from the import"
                        )
                    continue
                db.add(
                    PurchaseOrder(
                        id=row.id,
                        vendor_id=row.vendor_id,
                        lines=[
                            {
                                "sku": line.sku,
                                "quantity": str(line.quantity),
                                "remaining": str(line.quantity),
                                "unit_rate": str(line.unit_rate),
                            }
                            for line in row.lines
                        ],
                    )
                )
                created["purchase_orders"] += 1
    except IntegrityError as exc:
        raise HTTPException(
            409, "Receiving data changed during import. Review the IDs and retry."
        ) from exc
    return {
        "created": created,
        "purchase_order_ids": [order.id for order in body.purchase_orders],
    }
