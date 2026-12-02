import base64
import io
import hashlib
from datetime import timedelta
from concurrent.futures import ThreadPoolExecutor
from xml.etree import ElementTree
from zipfile import ZipFile
from PIL import Image, ImageDraw
from pypdf import PdfReader
from backend.tests.test_reconciliation_and_idempotency import (
    client as client,
    ready,
    COUNTS,
)
from backend.assurance import check_damage
from backend.config import settings
from backend.database import SessionLocal
from backend.models import Claim, ClaimAccess, ReceivingSession, SKU, utcnow


def committed(client) -> tuple[str, str]:
    sid = ready(client)
    r = client.post(
        f"/api/sessions/{sid}/approve-and-commit",
        headers={"X-Idempotency-Key": "p0-" + sid},
        json={"approved_by": "Manager"},
    )
    assert r.status_code == 200, r.text
    return sid, r.json()["claim_id"]


def bearer(url: str) -> dict:
    return {"Authorization": "Bearer " + url.split("#")[1]}


def test_three_sku_proactive_progress_and_grading(client):
    sid = client.post("/api/sessions", json={"po_id": "PO-2026-8860"}).json()["id"]
    r = client.post(f"/api/sessions/{sid}/invoice", data={"use_demo": "true"})
    assert r.status_code == 200, r.text
    assert len(r.json()["data"]["invoice"]["line_items"]) == 3
    client.patch(
        f"/api/sessions/{sid}/invoice/verify",
        json={"actor": "Supervisor", "fields": {"lot_number": "LOT-SH-26B"}},
    )
    client.post(
        f"/api/sessions/{sid}/damage-photo",
        data={"use_demo": "true", "sku": "SKU-OIL-1L-CTN"},
    )
    first = client.post(
        f"/api/sessions/{sid}/voice-turn",
        data={"transcript": "Mustard oil 1L ke 48 received usme 4 damaged"},
    )
    assert first.status_code == 200, first.text
    assert "Tea" in first.json()["text"]
    assert first.json()["session"]["data"]["mission"]["pending_skus"] == [
        "SKU-TEA-250G-CTN",
        "SKU-OIL-500ML-CTN",
    ]
    second = client.post(
        f"/api/sessions/{sid}/voice-turn", data={"transcript": "Tea pura aaya"}
    )
    assert second.status_code == 200, second.text
    assert "500ml" in second.json()["text"]
    third = client.post(
        f"/api/sessions/{sid}/voice-turn", data={"transcript": "500ml oil pura aaya"}
    )
    assert third.status_code == 200, third.text
    data = third.json()["session"]["data"]
    assert len(data["proposals"]) == 3
    assert data["proposals"]["SKU-OIL-1L-CTN"]["accepted"] == 44
    assert data["proposals"]["SKU-TEA-250G-CTN"]["accepted"] == 30
    assert data["proposals"]["SKU-OIL-500ML-CTN"]["accepted"] == 40
    assert data["mission"]["pending_skus"] == []
    assert data["damage_check"]["requires_clarification"]
    evidence = data["evidence"][0]
    assert evidence["damaged_visible"] == 1
    assert evidence["disposition"] == "UNSELLABLE"
    assert data["damage_check"]["lines"][0]["matches_voice"] is False
    counts = [
        *COUNTS,
        {"sku": "SKU-OIL-500ML-CTN", "accepted": "40", "damaged": "0", "short": "0"},
    ]
    r = client.post(
        f"/api/sessions/{sid}/confirm-breakdown",
        json={"actor": "Supervisor", "counts": counts},
    )
    assert r.status_code == 200, r.text
    assert r.json()["data"]["reconciliation"]["total"] == "13300.00"
    assert r.json()["data"]["mission"]["exceptions"] == 3


def test_driver_gate_snapshot_and_signature(client):
    sid = client.post("/api/sessions", json={}).json()["id"]
    client.post(f"/api/sessions/{sid}/invoice", data={"use_demo": "true"})
    client.patch(
        f"/api/sessions/{sid}/invoice/verify",
        json={"actor": "Supervisor", "fields": {"lot_number": "LOT-SH-26B"}},
    )
    client.post(f"/api/sessions/{sid}/damage-photo", data={"use_demo": "true"})
    client.post(
        f"/api/sessions/{sid}/voice-turn",
        data={"transcript": "48 received usme 4 damaged"},
    )
    client.post(
        f"/api/sessions/{sid}/confirm-breakdown",
        json={"actor": "Supervisor", "counts": COUNTS},
    )
    r = client.post(
        f"/api/sessions/{sid}/approve-and-commit",
        headers={"X-Idempotency-Key": "unsigned"},
        json={"approved_by": "Manager"},
    )
    assert r.status_code == 409
    assert "driver" in r.json()["detail"]
    snapshot = client.get(f"/api/sessions/{sid}").json()["data"]["receipt_hash"]
    body = {
        "driver_name": "Driver A",
        "snapshot_hash": snapshot,
        "method": "SIGNATURE",
        "signature_png": "",
        "consent": True,
    }
    assert (
        client.post(f"/api/sessions/{sid}/driver-attestation", json=body).status_code
        == 409
    )
    client.post(
        f"/api/sessions/{sid}/damage-clarification",
        json={
            "actor": "Supervisor",
            "explanation": "The image shows one of four separately inspected damaged cartons.",
        },
    )
    assert (
        client.post(f"/api/sessions/{sid}/driver-attestation", json=body).status_code
        == 409
    )  # stale hash
    body["snapshot_hash"] = client.get(f"/api/sessions/{sid}").json()["data"][
        "receipt_hash"
    ]
    image = Image.new("RGB", (720, 220), "white")
    ImageDraw.Draw(image).line(
        [(20, 130), (120, 40), (200, 170), (340, 50)], fill="black", width=5
    )
    out = io.BytesIO()
    image.save(out, format="PNG")
    body["signature_png"] = (
        "data:image/png;base64," + base64.b64encode(out.getvalue()).decode()
    )
    r = client.post(f"/api/sessions/{sid}/driver-attestation", json=body)
    assert r.status_code == 200, r.text
    assert r.json()["evidence_hash"] == hashlib.sha256(out.getvalue()).hexdigest()
    assert client.get(r.json()["artifact_url"]).content == out.getvalue()
    assert (
        client.post(f"/api/sessions/{sid}/driver-attestation", json=body).status_code
        == 409
    )
    assert (
        client.post(
            f"/api/sessions/{sid}/damage-clarification",
            json={
                "actor": "Supervisor",
                "explanation": "Changed explanation after the driver signed the receipt.",
            },
        ).status_code
        == 409
    )


def test_damage_fusion_does_not_sum_repeated_photos():
    sample = {
        "counts": [{"sku": "A", "damaged": "4"}],
        "evidence": [
            {
                "sku": "A",
                "damaged_visible": 1,
                "observation_confidence": 0.99,
                "sha256": str(i),
            }
            for i in range(4)
        ],
    }
    assert check_damage(sample)["requires_clarification"]
    sample["evidence"] = [
        {
            "sku": "A",
            "damaged_visible": 4,
            "observation_confidence": 0.94,
            "sha256": "one-wide-view",
        }
    ]
    assert check_damage(sample)["matches_voice"]
    sample["evidence"][0]["observation_confidence"] = 0.4
    assert check_damage(sample)["requires_clarification"]


def test_vendor_link_scope_rotation_and_acceptance(client):
    sid, claim = committed(client)
    old = client.post(f"/api/claims/{claim}/acceptance-link").json()
    fresh = client.post(f"/api/claims/{claim}/acceptance-link").json()
    assert (
        client.get("/api/vendor-claims/view", headers=bearer(old["url"])).status_code
        == 404
    )
    headers = bearer(fresh["url"])
    view = client.get("/api/vendor-claims/view", headers=headers)
    assert view.status_code == 200, view.text
    assert view.headers["cache-control"] == "no-store"
    assert view.json()["total"] == "13300.00"
    assert view.json()["expires_at"].endswith("+00:00")
    assert view.json()["driver"]["driver_name"] == "Ramesh Singh"
    assert "audit" not in view.json() and "session_id" not in view.json()
    assert (
        client.get("/api/vendor-claims/evidence/photo/0", headers=headers).status_code
        == 200
    )
    assert (
        client.get("/api/vendor-claims/evidence/photo/9", headers=headers).status_code
        == 404
    )
    assert client.get("/api/vendor-claims/view").status_code == 404
    body = {
        "decision": "ACCEPT",
        "respondent_name": "Sharma Accounts",
        "note": "Reviewed the evidence.",
        "consent": True,
    }

    def respond(_index):
        r = client.post("/api/vendor-claims/decision", headers=headers, json=body)
        assert r.status_code == 200, r.text
        return r.json()

    with ThreadPoolExecutor(max_workers=3) as pool:
        replies = list(pool.map(respond, range(3)))
    assert sum(r["idempotent_replay"] for r in replies) == 2
    assert (
        client.post(
            "/api/vendor-claims/decision",
            headers=headers,
            json={**body, "decision": "DISPUTE"},
        ).status_code
        == 409
    )
    with SessionLocal() as db:
        assert db.get(Claim, claim).status == "ACCEPTED_BY_VENDOR"
        assert db.get(ReceivingSession, sid).state == "VENDOR_DISPATCHED"
        assert db.get(SKU, "SKU-OIL-1L-CTN").sellable == 44
    assert client.get("/api/dashboard/metrics").json()["open_claims"] == 1
    r = client.post(
        f"/api/claims/{claim}/credit-notes",
        json={"actor": "Accountant", "reference": "CN-002", "amount": "13300.00"},
    )
    assert r.status_code == 200, r.text
    assert client.get(f"/api/sessions/{sid}").json()["state"] == "RESOLVED"


def test_vendor_dispute_expiry_and_operator_boundary(client):
    _, claim = committed(client)
    link = client.post(f"/api/claims/{claim}/acceptance-link").json()
    headers = bearer(link["url"])
    body = {
        "decision": "DISPUTE",
        "respondent_name": "Vendor Accounts",
        "note": "We need a review of the damaged count.",
        "consent": True,
    }
    original = settings.operations_access_key
    try:
        settings.operations_access_key = "a-long-local-test-operations-key"
        assert client.get("/api/sessions").status_code == 401
        assert client.get("/api/vendor-claims/view", headers=headers).status_code == 200
        assert (
            client.post("/api/auth/login", json={"access_key": "wrong"}).status_code
            == 401
        )
        assert (
            client.post(
                "/api/auth/login", json={"access_key": settings.operations_access_key}
            ).status_code
            == 200
        )
        assert client.get("/api/sessions").status_code == 200
        client.post("/api/auth/logout")
        assert (
            client.post(
                "/api/vendor-claims/decision", headers=headers, json=body
            ).status_code
            == 200
        )
    finally:
        settings.operations_access_key = original
    renewed = client.post(f"/api/claims/{claim}/acceptance-link").json()
    hashed = hashlib.sha256(renewed["url"].split("#")[1].encode()).hexdigest()
    with SessionLocal.begin() as db:
        db.get(ClaimAccess, hashed).expires_at = utcnow() - timedelta(seconds=1)
    assert (
        client.get(
            "/api/vendor-claims/view", headers=bearer(renewed["url"])
        ).status_code
        == 410
    )


def test_accountant_excel_pdf_exports(client):
    sid, claim = committed(client)
    xlsx = client.get(f"/api/claims/{claim}/export/xlsx")
    assert xlsx.status_code == 200, xlsx.text[:200]
    assert "attachment" in xlsx.headers["content-disposition"]
    with ZipFile(io.BytesIO(xlsx.content)) as archive:
        sheet = ElementTree.fromstring(archive.read("xl/worksheets/sheet2.xml"))
        ns = {"s": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
        assert sheet.find(".//s:c[@r='K2']/s:v", ns).text == "44"
        assert sheet.find(".//s:c[@r='L2']/s:v", ns).text == "4"
        assert sheet.find(".//s:c[@r='S2']/s:v", ns).text == "13300.00"
        assert len(sheet.findall(".//s:row", ns)) == 3
        assert not sheet.findall(
            ".//s:f", ns
        )  # frozen committed values, never executable user text
    pdf = client.get(f"/api/claims/{claim}/export/pdf")
    assert pdf.status_code == 200, pdf.text[:200]
    reader = PdfReader(io.BytesIO(pdf.content))
    text = "\n".join(page.extract_text() for page in reader.pages)
    assert "13300.00" in text and "Ramesh Singh" in text
    assert "Statutory GST" in text and "Damage evidence" in text
    assert len(reader.pages) >= 2
    assert client.get(f"/api/claims/{claim}/export/json").status_code == 404
