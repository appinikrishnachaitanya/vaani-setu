"""On-demand accountant handoff from committed database records.

The small OOXML writer keeps Decimal literals exact until Excel reads the file.
It uses no host-only spreadsheet runtime, so the same export works in Cloud Run.
"""

import io
from decimal import Decimal
from html import escape
from xml.etree.ElementTree import Element, SubElement, tostring
from zipfile import ZipFile, ZIP_DEFLATED
from fastapi import APIRouter, HTTPException
from fastapi.responses import Response
from backend.database import SessionLocal
from backend.models import Claim, PurchaseOrder, Vendor
from backend.services import get_session, audit, DISCLAIMER

router = APIRouter(prefix="/api")
NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"


def committed_record(claim_id: str) -> dict:
    with SessionLocal() as db:
        claim = db.get(Claim, claim_id)
        if not claim:
            raise HTTPException(404, "Committed claim not found")
        session = get_session(db, claim.session_id)
        return receipt_record(
            db, session, claim.id, claim.grn_id, claim.data, claim.status
        )


def receipt_record(db, session, claim_id, grn_id, match, status) -> dict:
    po = db.get(PurchaseOrder, session.po_id)
    vendor = db.get(Vendor, po.vendor_id)
    return {
        "demo": bool(session.data.get("invoice_is_demo")),
        "claim_id": claim_id or "",
        "grn_id": grn_id,
        "session_id": session.id,
        "po_id": po.id,
        "vendor_name": vendor.name,
        "gstin": vendor.gstin,
        "invoice_number": session.data["invoice"]["invoice_number"]["value"],
        "total": match["total"],
        "status": status,
        "lines": match["lines"],
        "driver": session.data.get("driver_attestation"),
        "evidence": session.data.get("evidence", []),
        "damage_check": session.data.get("damage_check", {}),
        "created_at": session.created_at.isoformat(),
        "disclaimer": DISCLAIMER,
    }


def column(index: int) -> str:
    result = ""
    while index:
        index, remainder = divmod(index - 1, 26)
        result = chr(65 + remainder) + result
    return result


def sheet_xml(
    rows: list[list[str | Decimal]],
    widths: list[int],
    header_row: int,
    currency_columns: set[int],
    title: bool = False,
) -> bytes:
    root = Element("worksheet", xmlns=NS)
    views = SubElement(root, "sheetViews")
    view = SubElement(views, "sheetView", workbookViewId="0", showGridLines="0")
    SubElement(
        view,
        "pane",
        xSplit="1",
        ySplit=str(header_row),
        topLeftCell=f"B{header_row + 1}",
        activePane="bottomRight",
        state="frozen",
    )
    cols = SubElement(root, "cols")
    for index, width in enumerate(widths, 1):
        SubElement(
            cols,
            "col",
            min=str(index),
            max=str(index),
            width=str(width),
            customWidth="1",
        )
    data = SubElement(root, "sheetData")
    for y, values in enumerate(rows, 1):
        wide_note = title and len(values) == 2 and len(str(values[1])) > 30
        row = SubElement(
            data,
            "row",
            r=str(y),
            ht="38" if wide_note else "30" if y == header_row else "25",
            customHeight="1",
        )
        for x, value in enumerate(values, 1):
            style = (
                "1"
                if y == header_row
                else "3"
                if title and y == 1
                else "2"
                if isinstance(value, Decimal)
                and (x in currency_columns or title and y == 8 and x == 2)
                else "4"
                if isinstance(value, Decimal)
                else "0"
            )
            cell = SubElement(row, "c", r=f"{column(x)}{y}", s=style)
            if isinstance(value, Decimal):
                cell.set("t", "n")
                SubElement(cell, "v").text = str(value)
            else:
                cell.set("t", "inlineStr")
                inline = SubElement(cell, "is")
                SubElement(
                    inline,
                    "t",
                    {"{http://www.w3.org/XML/1998/namespace}space": "preserve"},
                ).text = str(value)
    if header_row == 1:
        SubElement(root, "autoFilter", ref=f"A1:{column(len(widths))}{len(rows)}")
    if title:
        merges = SubElement(root, "mergeCells")
        SubElement(merges, "mergeCell", ref="A1:G1")
        for index, values in enumerate(rows, 1):
            if len(values) == 2 and len(str(values[1])) > 30:
                SubElement(merges, "mergeCell", ref=f"B{index}:G{index}")
    SubElement(
        root,
        "pageMargins",
        left=".25",
        right=".25",
        top=".5",
        bottom=".5",
        header=".2",
        footer=".2",
    )
    SubElement(
        root,
        "pageSetup",
        orientation="landscape",
        paperSize="9",
        fitToWidth="1",
        fitToHeight="0",
    )
    return tostring(root, encoding="utf-8", xml_declaration=True)


def excel_bytes(record: dict) -> bytes:
    headers = [
        "GRN ID",
        "PO ID",
        "Claim ID",
        "Vendor",
        "Invoice",
        "SKU",
        "UOM",
        "PO cartons",
        "Billed cartons",
        "Received cartons",
        "Accepted cartons",
        "Quarantine cartons",
        "Short cartons",
        "PO rate INR",
        "Invoice rate INR",
        "Short claim INR",
        "Damage claim INR",
        "Rate claim INR",
        "Claim total INR",
    ]
    imports: list[list[str | Decimal]] = [headers]
    summary: list[list[str | Decimal]] = [
        ["VaaniSetu Goods Receipt Note"],
        ["GRN", record["grn_id"]],
        ["Purchase order", record["po_id"]],
        ["Vendor", record["vendor_name"]],
        ["GSTIN", record["gstin"]],
        ["Invoice", record["invoice_number"]],
        ["Commercial claim", record["claim_id"]],
        ["Claim total INR", Decimal(record["total"])],
        [
            "Accounting handoff",
            ("DEMO RECEIPT. " if record.get("demo") else "")
            + "Manual import. All quantities are cartons. Review the target ERP mapping before import.",
        ],
        [],
        [
            "SKU",
            "Accepted CTN",
            "Quarantine CTN",
            "Short CTN",
            "PO rate INR",
            "Invoice rate INR",
            "Claim INR",
        ],
    ]
    for row in record["lines"]:
        amounts = [Decimal(row[k]) for k in ("ordered", "invoice_qty")]
        accepted, damaged, short = (
            Decimal(row[k]) for k in ("accepted", "damaged", "short")
        )
        imports.append(
            [
                record["grn_id"],
                record["po_id"],
                record["claim_id"],
                record["vendor_name"],
                record["invoice_number"],
                row["sku"],
                "CARTON",
                *amounts,
                accepted + damaged,
                accepted,
                damaged,
                short,
                Decimal(row["po_rate"]),
                Decimal(row["invoice_rate"]),
                Decimal(row["components"]["SHORT_DELIVERY"]),
                Decimal(row["components"]["DAMAGED_GOODS"]),
                Decimal(row["components"]["PRICE_MISMATCH"]),
                Decimal(row["claim"]),
            ]
        )
        summary.append(
            [
                row["sku"],
                accepted,
                damaged,
                short,
                Decimal(row["po_rate"]),
                Decimal(row["invoice_rate"]),
                Decimal(row["claim"]),
            ]
        )
    summary.extend(
        [
            [],
            [
                "Driver",
                record["driver"]["driver_name"]
                if record["driver"]
                else "Not captured on this legacy receipt",
            ],
            [
                "Signed receipt SHA-256",
                record["driver"]["snapshot_hash"] if record["driver"] else "",
            ],
            ["Claim status", record["status"]],
            ["Statutory treatment", record["disclaimer"]],
        ]
    )
    for evidence in record["evidence"]:
        summary.append(["Evidence SHA-256", evidence["sha256"], evidence["timestamp"]])
    styles = f'''<?xml version="1.0" encoding="UTF-8"?><styleSheet xmlns="{NS}"><fonts count="3"><font><sz val="11"/><color rgb="FF18283D"/><name val="Arial"/></font><font><b/><sz val="11"/><color rgb="FFFFFFFF"/><name val="Arial"/></font><font><b/><sz val="16"/><color rgb="FF18283D"/><name val="Arial"/></font></fonts><fills count="3"><fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill><fill><patternFill patternType="solid"><fgColor rgb="FF18283D"/><bgColor indexed="64"/></patternFill></fill></fills><borders count="1"><border/></borders><cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs><cellXfs count="5"><xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"><alignment vertical="center" wrapText="1"/></xf><xf numFmtId="0" fontId="1" fillId="2" borderId="0" xfId="0"><alignment horizontal="center" vertical="center" wrapText="1"/></xf><xf numFmtId="4" fontId="0" fillId="0" borderId="0" xfId="0" applyNumberFormat="1"><alignment horizontal="right" vertical="center"/></xf><xf numFmtId="0" fontId="2" fillId="0" borderId="0" xfId="0"/><xf numFmtId="3" fontId="0" fillId="0" borderId="0" xfId="0" applyNumberFormat="1"><alignment horizontal="right" vertical="center"/></xf></cellXfs><cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles></styleSheet>'''
    content_types = (
        '<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/><Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/>'
        + "".join(
            f'<Override PartName="/xl/worksheets/sheet{i}.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
            for i in (1, 2)
        )
        + "</Types>"
    )
    output = io.BytesIO()
    with ZipFile(output, "w", ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml", content_types)
        archive.writestr(
            "_rels/.rels",
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/></Relationships>',
        )
        archive.writestr(
            "xl/workbook.xml",
            f'<workbook xmlns="{NS}" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets><sheet name="GRN Summary" sheetId="1" r:id="rId1"/><sheet name="GRN Import" sheetId="2" r:id="rId2"/></sheets></workbook>',
        )
        archive.writestr(
            "xl/_rels/workbook.xml.rels",
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            + "".join(
                f'<Relationship Id="rId{i}" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet{i}.xml"/>'
                for i in (1, 2)
            )
            + '<Relationship Id="rId3" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/></Relationships>',
        )
        archive.writestr("xl/styles.xml", styles)
        archive.writestr(
            "xl/worksheets/sheet1.xml",
            sheet_xml(summary, [35, 38, 22, 18, 21, 21, 21], 11, {5, 6, 7}, True),
        )
        archive.writestr(
            "xl/worksheets/sheet2.xml",
            sheet_xml(
                imports, [29, 20, 29, 30, 20, 29, 14] + [20] * 12, 1, set(range(14, 20))
            ),
        )
    return output.getvalue()


def pdf_bytes(record: dict) -> bytes:
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
    from reportlab.platypus import (
        SimpleDocTemplate,
        Paragraph,
        Spacer,
        Table,
        TableStyle,
        Image,
        PageBreak,
        KeepTogether,
    )
    from backend.agent.tools import image_bytes
    from backend.config import ROOT

    styles = getSampleStyleSheet()
    styles.add(
        ParagraphStyle(
            name="Fine",
            fontName="Helvetica",
            fontSize=8,
            leading=12,
            textColor=colors.HexColor("#526174"),
        )
    )
    styles.add(
        ParagraphStyle(
            name="Hash",
            fontName="Courier",
            fontSize=7,
            leading=11,
            wordWrap="CJK",
            textColor=colors.HexColor("#365b4c"),
        )
    )
    styles["BodyText"].fontSize = 10
    styles["BodyText"].leading = 15
    p = lambda text, style="BodyText": Paragraph(escape(str(text)), styles[style])
    out = io.BytesIO()
    document = SimpleDocTemplate(
        out,
        pagesize=A4,
        rightMargin=38,
        leftMargin=38,
        topMargin=44,
        bottomMargin=65,
        title=f"{record['claim_id']} Commercial Claim Packet",
        author="VaaniSetu",
    )
    story = [
        p("VAANISETU", "Heading1"),
        p("Goods Receipt Note & Commercial Claim", "Heading2"),
        p(record["vendor_name"]),
        p(f"{record['grn_id']} / {record['claim_id']}", "Fine"),
        Spacer(1, 14),
    ]
    if record.get("demo"):
        story.append(p("DEMO RECEIPT - generated from supplied sample assets", "Fine"))
    for label, value in [
        ("Purchase order", record["po_id"]),
        ("Invoice", record["invoice_number"]),
        ("Vendor GSTIN", record["gstin"]),
        ("Claim status", record["status"]),
    ]:
        story.append(p(f"{label}: {value}"))
    story.extend(
        [
            Spacer(1, 12),
            p(f"Proposed commercial claim: INR {record['total']}", "Heading2"),
            p("Receipt quantities (cartons)", "Heading3"),
        ]
    )

    def table(rows, widths):
        t = Table(rows, colWidths=widths, repeatRows=1, hAlign="LEFT")
        t.setStyle(
            TableStyle(
                [
                    ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#18283d")),
                    ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                    ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                    ("FONTSIZE", (0, 0), (-1, -1), 8),
                    ("LEADING", (0, 0), (-1, -1), 12),
                    ("TOPPADDING", (0, 0), (-1, -1), 9),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 9),
                    ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                    ("ALIGN", (1, 1), (-1, -1), "RIGHT"),
                    (
                        "ROWBACKGROUNDS",
                        (0, 1),
                        (-1, -1),
                        [colors.HexColor("#f1f5f7"), colors.white],
                    ),
                    ("LINEBELOW", (0, 0), (-1, 0), 1, colors.HexColor("#10b981")),
                ]
            )
        )
        return t

    rows = [["SKU", "PO", "Billed", "Accept", "Quar.", "Short", "PO INR", "Bill INR"]]
    rows.extend(
        [
            [
                r["sku"],
                r["ordered"],
                r["invoice_qty"],
                r["accepted"],
                r["damaged"],
                r["short"],
                r["po_rate"],
                r["invoice_rate"],
            ]
            for r in record["lines"]
        ]
    )
    story.extend(
        [
            table(rows, [145, 33, 35, 40, 36, 35, 65, 65]),
            Spacer(1, 15),
            p("Commercial discrepancy calculation (INR)", "Heading3"),
        ]
    )
    rows = [["SKU", "Short delivery", "Damaged goods", "Rate variance", "Claim"]]
    rows.extend(
        [
            [
                r["sku"],
                r["components"]["SHORT_DELIVERY"],
                r["components"]["DAMAGED_GOODS"],
                r["components"]["PRICE_MISMATCH"],
                r["claim"],
            ]
            for r in record["lines"]
        ]
    )
    rows.append(["TOTAL", "", "", "", record["total"]])
    story.extend([table(rows, [145, 78, 80, 75, 76]), Spacer(1, 16)])
    driver = record["driver"]
    if driver or record["evidence"] or record["damage_check"].get("clarification"):
        story.append(PageBreak())
    if driver:
        block = [
            p("Driver acknowledgment", "Heading3"),
            p(
                f"{driver['driver_name']} / {driver['method']} / {driver['timestamp']}",
                "Fine",
            ),
        ]
        if driver["method"] == "VOICE":
            block.append(p("Driver declaration: " + driver.get("declaration", "")))
            block.append(p("Recording SHA-256: " + driver["evidence_hash"], "Hash"))
        if driver.get("artifact_url") and driver["method"] == "SIGNATURE":
            raw, _ = image_bytes(
                str(ROOT / "uploads" / driver["artifact_url"].split("/")[-1])
            )
            image = Image(io.BytesIO(raw))
            image._restrictSize(230, 80)
            block.append(image)
        block.extend(
            [
                p("Signed receipt SHA-256: " + driver["snapshot_hash"], "Hash"),
                p(
                    "Recorded acknowledgment; identity and legal enforceability are not independently verified.",
                    "Fine",
                ),
            ]
        )
        story.append(KeepTogether(block))
    explanation = record["damage_check"].get("clarification")
    if explanation:
        story.extend(
            [
                Spacer(1, 10),
                p("Supervisor explanation of visual count mismatch", "Heading3"),
                p(explanation["explanation"]),
                p(explanation["actor"] + " / " + explanation["timestamp"], "Fine"),
            ]
        )
    if record["evidence"]:
        story.extend(
            [Spacer(1, 14), p("Damage evidence & chain of custody", "Heading1")]
        )
        for number, e in enumerate(record["evidence"], 1):
            category, name = e["url"].split("/")[-2:]
            raw, _ = image_bytes(
                str(ROOT / ("demo_assets" if category == "demo" else "uploads") / name)
            )
            image = Image(io.BytesIO(raw))
            image._restrictSize(455, 225)
            story.append(
                KeepTogether(
                    [
                        p(
                            f"Evidence {number}: {e['damage_type']} / {e.get('disposition', e['severity'])}",
                            "Heading3",
                        ),
                        image,
                        Spacer(1, 8),
                        p(e["visual_audit_summary"]),
                        p(
                            f"Captured: {e['timestamp']} / Visible damaged cartons: {e.get('damaged_visible', 'not graded')}",
                            "Fine",
                        ),
                        p("SHA-256: " + e["sha256"], "Hash"),
                        Spacer(1, 20),
                    ]
                )
            )

    def footer(canvas, doc):
        canvas.saveState()
        canvas.setStrokeColor(colors.HexColor("#cbd5df"))
        canvas.line(38, 55, A4[0] - 38, 55)
        text = Paragraph(escape(DISCLAIMER.replace("—", "-")), styles["Fine"])
        text.wrap(A4[0] - 100, 40)
        text.drawOn(canvas, 38, 22)
        canvas.setFont("Helvetica", 8)
        canvas.drawRightString(A4[0] - 38, 10, str(doc.page))
        canvas.restoreState()

    document.build(story, onFirstPage=footer, onLaterPages=footer)
    return out.getvalue()


@router.get("/claims/{claim_id}/export/{format}")
def export(claim_id: str, format: str) -> Response:
    if format not in {"xlsx", "pdf"}:
        raise HTTPException(404, "Choose an Excel or PDF export")
    return export_record(committed_record(claim_id), format)


@router.get("/receipts/{session_id}/export/xlsx")
def export_receipt(session_id: str) -> Response:
    with SessionLocal() as db:
        session = get_session(db, session_id)
        commit = session.data.get("commit")
        if not commit:
            raise HTTPException(404, "Committed receipt not found")
        record = receipt_record(
            db,
            session,
            commit["claim_id"],
            commit["grn_id"],
            session.data["reconciliation"],
            "RECEIPT_ONLY"
            if not commit["claim_id"]
            else db.get(Claim, commit["claim_id"]).status,
        )
    return export_record(record, "xlsx")


def export_record(record: dict, format: str) -> Response:
    claim_id = record["claim_id"]
    content = excel_bytes(record) if format == "xlsx" else pdf_bytes(record)
    with SessionLocal.begin() as db:
        audit(
            db,
            record["session_id"],
            "ACCOUNTANT_EXPORT_GENERATED",
            "Accountant",
            {},
            {"claim_id": claim_id, "grn_id": record["grn_id"], "format": format},
        )
    filename = (
        f"{record['grn_id']}.xlsx" if format == "xlsx" else f"{claim_id}-packet.pdf"
    )
    mime = (
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        if format == "xlsx"
        else "application/pdf"
    )
    return Response(
        content=content,
        media_type=mime,
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Cache-Control": "no-store",
        },
    )
