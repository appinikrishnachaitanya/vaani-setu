from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal

from sqlalchemy import func, select

from backend.tests import test_reconciliation_and_idempotency as receiving

client = receiving.client
PO = "PO-2026-8860"
OIL = "SKU-OIL-1L-CTN"


def prepare_three_sku_receipt(
    client, invoice_reference="INV-ST-9060", invoice_date="2026-11-22"
):
    sid = client.post("/api/sessions", json={"po_id": PO}).json()["id"]
    path = f"/api/sessions/{sid}"
    assert client.post(f"{path}/invoice", data={"use_demo": "true"}).is_success
    assert client.patch(
        f"{path}/invoice/verify",
        json={
            "actor": "Supervisor",
            "fields": {
                "lot_number": "LOT-SH-26B",
                "invoice_number": invoice_reference,
                "invoice_date": invoice_date,
            },
        },
    ).is_success
    assert client.post(f"{path}/damage-photo", data={"use_demo": "true"}).is_success
    for turn in (
        "48 cartons aaye usme 4 damaged hain",
        "Tea pura aaya",
        "500ml oil pura aaya",
    ):
        assert client.post(f"{path}/voice-turn", data={"transcript": turn}).is_success
    counts = [
        *receiving.COUNTS,
        {"sku": "SKU-OIL-500ML-CTN", "accepted": "40", "damaged": "0", "short": "0"},
    ]
    assert client.post(
        f"{path}/confirm-breakdown", json={"actor": "Supervisor", "counts": counts}
    ).is_success
    receiving.co_sign(client, sid)
    return sid


def approve(client, sid):
    return client.post(
        f"/api/sessions/{sid}/approve-and-commit",
        headers={"X-Idempotency-Key": sid},
        json={"approved_by": "Manager"},
    )


def enterprise_headers(monkeypatch):
    from backend.config import settings
    from backend.routes import enterprise

    account = "review@example.iam.gserviceaccount.com"
    monkeypatch.setattr(settings, "enterprise_agent_audience", "https://test.run.app")
    monkeypatch.setattr(settings, "enterprise_agent_service_account", account)
    monkeypatch.setattr(
        enterprise.id_token,
        "verify_oauth2_token",
        lambda *_args, **_kwargs: {"email": account, "email_verified": True},
    )
    return {"Authorization": "Bearer demo-identity"}


def test_second_truck_closes_po_and_leaves_original_claim_open(client, monkeypatch):
    from backend.database import SessionLocal
    from backend.models import SKU, Claim, PurchaseOrder

    first_sid = prepare_three_sku_receipt(client)
    first = approve(client, first_sid).json()
    assert first["claim_id"]
    headers = enterprise_headers(monkeypatch)
    queue = client.get("/api/enterprise/receipts/backorders", headers=headers).json()[
        "backorders"
    ]
    assert queue[0]["outstanding"] == [{"sku": OIL, "cartons_due": "2"}]

    duplicate_sid = client.post("/api/sessions", json={"po_id": PO}).json()["id"]
    assert client.post(
        f"/api/sessions/{duplicate_sid}/invoice", data={"use_demo": "true"}
    ).is_success
    duplicate = client.patch(
        f"/api/sessions/{duplicate_sid}/invoice/verify",
        json={
            "actor": "Supervisor",
            "fields": {"invoice_number": " inv-st-9060 ", "lot_number": "LOT-SH-26B"},
        },
    )
    assert duplicate.status_code == 409
    assert first["grn_id"] in duplicate.json()["detail"]

    sid = client.post("/api/sessions", json={"po_id": PO}).json()["id"]
    path = f"/api/sessions/{sid}"
    bill = client.post(
        f"{path}/invoice", data={"use_demo": "true", "balance_demo": "true"}
    ).json()["data"]["invoice"]
    assert bill["invoice_number"]["value"] == "INV-ST-9061"
    assert [row["sku"]["value"] for row in bill["line_items"]] == [OIL]
    assert client.patch(
        f"{path}/invoice/verify",
        json={"actor": "Supervisor", "fields": {"lot_number": "LOT-SH-26B"}},
    ).is_success
    voice = client.post(
        f"{path}/voice-turn", data={"transcript": "Baaki dono cartons aa gaye"}
    ).json()["session"]["data"]
    assert list(voice["proposals"]) == [OIL]
    assert voice["proposals"][OIL]["accepted"] == 2
    data = client.post(
        f"{path}/confirm-breakdown",
        json={
            "actor": "Supervisor",
            "counts": [{"sku": OIL, "accepted": "2", "damaged": "0", "short": "0"}],
        },
    ).json()["data"]
    assert data["reconciliation"]["total"] == "0.00"
    receiving.co_sign(client, sid)
    second_response = approve(client, sid)
    assert second_response.is_success, second_response.text
    second = second_response.json()
    assert second["claim_id"] is None and second["grn_id"] != first["grn_id"]
    assert approve(client, sid).json()["idempotent_replay"]
    assert client.get(f"{path}").json()["state"] == "COMMITTED_GRN"
    assert client.get(f"/api/receipts/{sid}/export/xlsx").content.startswith(b"PK")
    assert (
        client.get("/api/enterprise/receipts/backorders", headers=headers).json()[
            "backorders"
        ]
        == []
    )
    assert client.get("/api/dashboard/metrics").json()["backorders"] == []
    with SessionLocal() as db:
        assert db.get(PurchaseOrder, PO).status == "CLOSED"
        assert db.get(SKU, OIL).sellable == Decimal(46)
        assert db.get(Claim, first["claim_id"]).status == "DRAFT"
        assert db.scalar(select(func.count()).select_from(Claim)) == 1


def test_same_supplier_invoice_cannot_commit_concurrently_across_pos(client):
    one = receiving.ready(client)
    two = prepare_three_sku_receipt(client, invoice_reference="INV-ST-9042")
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda sid: approve(client, sid), (one, two)))
    assert sorted(response.status_code for response in results) == [200, 409]
    failed = next(response for response in results if response.status_code == 409)
    assert "Duplicate supplier invoice" in failed.json()["detail"]


def test_invoice_supplier_and_financial_year_boundary(client):
    first = prepare_three_sku_receipt(client, invoice_date="2026-03-31")
    assert approve(client, first).is_success
    sid = client.post("/api/sessions", json={"po_id": PO}).json()["id"]
    path = f"/api/sessions/{sid}/invoice"
    assert client.post(path, data={"use_demo": "true"}).is_success
    verified = {"invoice_number": " inv-st-9060 ", "lot_number": "LOT-SH-26B"}

    def verify(**changes):
        return client.patch(
            f"{path}/verify",
            json={"actor": "Supervisor", "fields": {**verified, **changes}},
        )

    assert verify(invoice_date="2026-04-01", gstin="29AAFCK8821M1Z2").status_code == 422
    assert verify(invoice_date="2026-02-30").status_code == 422
    assert verify(invoice_date="2025-04-01").status_code == 409
    assert verify(invoice_date="2026-04-01").json()["data"]["invoice_verified"]


def test_credit_note_balances_replay_and_enterprise_followup(client, monkeypatch):
    sid = receiving.ready(client)
    claim = approve(client, sid).json()["claim_id"]
    path = f"/api/claims/{claim}"
    for status in ("SENT_TO_VENDOR", "VENDOR_DISPUTED"):
        assert client.patch(
            f"{path}/status", json={"actor": "Manager", "status": status}
        ).is_success
    assert (
        client.patch(
            f"{path}/status", json={"actor": "Manager", "status": "CREDIT_NOTE_SETTLED"}
        ).status_code
        == 409
    )
    note = {"reference": "CN-19", "amount": "5000.00", "actor": "Accountant"}
    partial = client.post(f"{path}/credit-notes", json=note).json()
    assert partial["status"] == "VENDOR_DISPUTED"
    assert partial["credited_amount"] == "5000.00"
    assert partial["remaining_amount"] == "8300.00"
    replay = client.post(
        f"{path}/credit-notes", json={**note, "reference": " cn-19 "}
    ).json()
    assert replay["idempotent_replay"] and len(replay["credit_notes"]) == 1
    assert (
        client.post(
            f"{path}/credit-notes", json={**note, "amount": "5010.00"}
        ).status_code
        == 409
    )
    assert (
        client.post(
            f"{path}/credit-notes",
            json={**note, "reference": "CN-20", "amount": "8300.01"},
        ).status_code
        == 409
    )
    headers = enterprise_headers(monkeypatch)
    queue = client.get("/api/enterprise/receipts/exceptions", headers=headers).json()[
        "exceptions"
    ]
    assert (
        queue[0]["remaining_amount"] == "8300.00"
        and queue[0]["next_owner"] == "Accountant"
    )
    final = client.post(
        f"{path}/credit-notes", json={**note, "reference": "CN-20", "amount": "8300.00"}
    ).json()
    assert (
        final["remaining_amount"] == "0.00" and final["status"] == "CREDIT_NOTE_SETTLED"
    )
    assert client.get(f"/api/sessions/{sid}").json()["state"] == "RESOLVED"
    assert (
        client.get("/api/enterprise/receipts/exceptions", headers=headers).json()[
            "exceptions"
        ]
        == []
    )
