from decimal import Decimal
from PIL import Image, ImageDraw, ImageFont, PngImagePlugin
from backend.config import ROOT
from backend.database import Base, engine, SessionLocal
from backend.models import Vendor, SKU, PurchaseOrder


def line(sku: str, qty: str, rate: str) -> dict:
    return {"sku": sku, "quantity": qty, "unit_rate": rate, "remaining": qty}


def generate_assets() -> None:
    directory = ROOT / "demo_assets"
    directory.mkdir(exist_ok=True)
    try:
        font = ImageFont.truetype("DejaVuSans.ttf", 30)
        title = ImageFont.truetype("DejaVuSans.ttf", 52)
    except OSError:
        try:
            font = ImageFont.truetype("C:/Windows/Fonts/arial.ttf", 30)
            title = ImageFont.truetype("C:/Windows/Fonts/arialbd.ttf", 52)
        except OSError:
            font = title = ImageFont.load_default()
    invoice = directory / "sharma_invoice_9042.png"
    if not invoice.exists():
        im = Image.new("RGB", (1500, 1900), "#f8f7f2")
        d = ImageDraw.Draw(im)
        d.rectangle((60, 60, 1440, 1840), outline="#263449", width=3)
        d.text((100, 110), "SHARMA TRADERS PVT LTD", font=title, fill="#18283d")
        texts = [
            (240, "TAX INVOICE | INV-ST-9042"),
            (310, "GSTIN: 27AABCS1429B1Z5"),
            (370, "Bhiwandi, Maharashtra"),
            (470, "Bill to: VaaniSetu Warehouse | PO-2026-8841"),
            (550, "Date: 22 November 2026 | Payment: Net 30"),
            (690, "SKU / DESCRIPTION                 QTY      RATE       AMOUNT"),
            (820, "SKU-OIL-1L-CTN                    50       1850.00    92500.00"),
            (890, "Mustard Oil 1L | 12 pouches per carton"),
            (1050, "SKU-TEA-250G-CTN                 30       2400.00    72000.00"),
            (1120, "Assam Gold Tea 250g | 40 packs per carton"),
            (1430, "Taxable value: INR 164,500.00"),
            (1500, "GST adjustments to be recorded in accounting ERP"),
            (1740, "Authorised Signatory                   Sharma Traders"),
        ]
        for y, text in texts:
            d.text((100, y), text, font=font, fill="#253348")
        d.text((100, 1280), "Lot number: LOT-SH-26B", font=font, fill="#b9b8b1")
        for y in [650, 760, 1220, 1400, 1650]:
            d.line((90, y, 1410, y), fill="#b1b6b8", width=2)
        im.save(invoice)
    damage = directory / "damaged_carton_sample.png"
    if not damage.exists():
        im = Image.new("RGB", (1400, 1000), "#263440")
        d = ImageDraw.Draw(im)
        for y in range(650, 1000, 45):
            d.line((0, y, 1400, y), fill="#344451", width=3)
        d.polygon(
            [(240, 260), (920, 200), (1180, 410), (1080, 790), (270, 810)],
            fill="#9d7348",
            outline="#d3af75",
            width=5,
        )
        d.polygon([(240, 260), (470, 90), (1120, 120), (920, 200)], fill="#c49c69")
        d.polygon([(920, 200), (1120, 120), (1220, 340), (1180, 410)], fill="#76543a")
        d.polygon(
            [(240, 260), (330, 335), (275, 410), (360, 500), (270, 810)], fill="#5f4434"
        )
        d.ellipse((340, 580, 870, 820), fill="#6c6046")
        d.rectangle((540, 290, 590, 780), fill="#c8b48d")
        d.text((650, 420), "MUSTARD OIL 1L", font=font, fill="#252015")
        d.text((650, 480), "12 POUCHES / CARTON", font=font, fill="#252015")
        d.text(
            (40, 40),
            "DEMO EVIDENCE | DOCK 04 | 2026-11-22 09:42 UTC",
            font=font,
            fill="white",
        )
        d.text(
            (40, 910),
            "ILLUSTRATED SAMPLE - upload real evidence for visual inspection",
            font=font,
            fill="white",
        )
        meta = PngImagePlugin.PngInfo()
        meta.add_text("captured_at", "2026-11-22T09:42:00Z")
        im.save(damage, pnginfo=meta)


def seed(*, include_samples: bool = True) -> None:
    Base.metadata.create_all(engine)
    if engine.dialect.name == "sqlite":
        with engine.begin() as connection:
            for action in ("UPDATE", "DELETE"):
                connection.exec_driver_sql(
                    f"CREATE TRIGGER IF NOT EXISTS audit_no_{action.lower()} BEFORE {action} ON audit_events BEGIN SELECT RAISE(ABORT, 'Audit events are immutable'); END"
                )
    elif engine.dialect.name == "postgresql":
        with engine.begin() as connection:
            connection.exec_driver_sql(
                "CREATE OR REPLACE FUNCTION reject_audit_mutation() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN RAISE EXCEPTION 'Audit events are immutable'; END; $$"
            )
            connection.exec_driver_sql(
                "DROP TRIGGER IF EXISTS audit_immutable ON audit_events"
            )
            connection.exec_driver_sql(
                "CREATE TRIGGER audit_immutable BEFORE UPDATE OR DELETE ON audit_events FOR EACH ROW EXECUTE FUNCTION reject_audit_mutation()"
            )
    if engine.dialect.name == "sqlite":
        with engine.begin() as connection:
            for action in ("UPDATE", "DELETE"):
                connection.exec_driver_sql(
                    f"CREATE TRIGGER IF NOT EXISTS driver_no_{action.lower()} BEFORE {action} ON driver_attestations BEGIN SELECT RAISE(ABORT, 'Driver attestations are immutable'); END"
                )
    elif engine.dialect.name == "postgresql":
        with engine.begin() as connection:
            connection.exec_driver_sql(
                "DROP TRIGGER IF EXISTS driver_immutable ON driver_attestations"
            )
            connection.exec_driver_sql(
                "CREATE TRIGGER driver_immutable BEFORE UPDATE OR DELETE ON driver_attestations FOR EACH ROW EXECUTE FUNCTION reject_audit_mutation()"
            )
    if not include_samples:
        return
    with SessionLocal.begin() as db:
        if not db.get(Vendor, "VND-001"):
            db.add_all(
                [
                    Vendor(
                        id="VND-001",
                        name="Sharma Traders Pvt Ltd",
                        gstin="27AABCS1429B1Z5",
                        city="Bhiwandi, Maharashtra",
                        whatsapp="",
                    ),
                    Vendor(
                        id="VND-002",
                        name="Kaveri Agro & Packaging",
                        gstin="29AAFCK8821M1Z2",
                        city="Peenya, Bengaluru",
                        whatsapp="",
                    ),
                ]
            )
            db.flush()
            db.add_all(
                [
                    SKU(
                        id="SKU-OIL-1L-CTN",
                        name="Mustard Oil 1L Pouch Carton",
                        base_uom="CARTON",
                        pack_size=12,
                        inner_uom="POUCH_1L",
                        weight_kg=Decimal("11.20"),
                    ),
                    SKU(
                        id="SKU-OIL-500ML-CTN",
                        name="Mustard Oil 500ml Pouch Carton",
                        base_uom="CARTON",
                        pack_size=24,
                        inner_uom="POUCH_500ML",
                        weight_kg=Decimal("11.40"),
                    ),
                    SKU(
                        id="SKU-TEA-250G-CTN",
                        name="Assam Gold Tea 250g Carton",
                        base_uom="CARTON",
                        pack_size=40,
                        inner_uom="PACK_250G",
                        weight_kg=Decimal("10.00"),
                    ),
                ]
            )
            db.add_all(
                [
                    PurchaseOrder(
                        id="PO-2026-8841",
                        vendor_id="VND-001",
                        lines=[
                            line("SKU-OIL-1L-CTN", "50", "1800.00"),
                            line("SKU-TEA-250G-CTN", "30", "2400.00"),
                        ],
                    ),
                    PurchaseOrder(
                        id="PO-2026-8855",
                        vendor_id="VND-002",
                        lines=[line("SKU-OIL-500ML-CTN", "40", "1950.00")],
                    ),
                ]
            )
        db.flush()
        if not db.get(PurchaseOrder, "PO-2026-8860"):
            db.add(
                PurchaseOrder(
                    id="PO-2026-8860",
                    vendor_id="VND-001",
                    lines=[
                        line("SKU-OIL-1L-CTN", "50", "1800.00"),
                        line("SKU-TEA-250G-CTN", "30", "2400.00"),
                        line("SKU-OIL-500ML-CTN", "40", "1950.00"),
                    ],
                )
            )
    generate_assets()
    generate_multi_sku_invoice()
    generate_multi_sku_invoice(balance=True)
    generate_multi_sku_invoice(dated=True)
    generate_multi_sku_invoice(balance=True, dated=True)


def generate_multi_sku_invoice(*, balance: bool = False, dated: bool = False) -> None:
    invoice_id = "9061" if balance else "9060"
    filename = f"sharma_invoice_{invoice_id}{'_dated' if dated else ''}.png"
    path = ROOT / "demo_assets" / filename
    if path.exists():
        return
    image = Image.new("RGB", (1500, 1900), "#f8f7f2")
    draw = ImageDraw.Draw(image)
    try:
        font = ImageFont.truetype("DejaVuSans.ttf", 30)
    except OSError:
        font = ImageFont.truetype("C:/Windows/Fonts/arial.ttf", 30)
    rows = [
        (110, "SHARMA TRADERS PVT LTD"),
        (240, f"TAX INVOICE | INV-ST-{invoice_id}"),
        (310, "GSTIN: 27AABCS1429B1Z5"),
        (470, "VaaniSetu Warehouse | PO-2026-8860"),
        (690, "SKU                                  QTY      RATE INR"),
        (
            820,
            "SKU-OIL-1L-CTN                        2       1800.00"
            if balance
            else "SKU-OIL-1L-CTN                       50       1850.00",
        ),
        (900, "12 x 1L pouches per carton"),
    ]
    if dated:
        rows.append((550, f"Date: {'23' if balance else '22'} November 2026"))
    if not balance:
        rows.extend(
            [
                (1050, "SKU-TEA-250G-CTN                    30       2400.00"),
                (1130, "40 x 250g packs per carton"),
                (1220, "SKU-OIL-500ML-CTN                   40       1950.00"),
                (1300, "24 x 500ml pouches per carton"),
            ]
        )
    rows.extend(
        [
            (
                1630,
                "Taxable value: INR 3,600.00"
                if balance
                else "Taxable value: INR 242,500.00",
            ),
            (1740, "DEMO INVOICE | Authorised signatory"),
        ]
    )
    draw.rectangle((60, 60, 1440, 1840), outline="#263449", width=3)
    for y, text in rows:
        draw.text((100, y), text, font=font, fill="#253348")
    draw.text((100, 1440), "Lot number: LOT-SH-26B", font=font, fill="#b9b8b1")
    image.save(path)
