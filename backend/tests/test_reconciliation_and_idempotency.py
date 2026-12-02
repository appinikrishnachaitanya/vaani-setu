import os
import tempfile
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from pathlib import Path
import pytest

_directory = tempfile.TemporaryDirectory(prefix="vaanisetu-test-")
os.environ["DATABASE_URL"] = "sqlite:///" + str(
    Path(_directory.name) / "test.db"
).replace("\\", "/")
os.environ["ENABLE_SAMPLE_DATA"] = "true"
os.environ["GEMINI_API_KEY"] = ""
os.environ["OPERATIONS_ACCESS_KEY"] = ""
os.environ["GOOGLE_GENAI_USE_VERTEXAI"] = "false"

from fastapi.testclient import TestClient
from sqlalchemy import select, func
from backend.main import app
from backend.database import Base, engine, SessionLocal
from backend.seed import seed
from backend.services import reconcile
from backend.agent.tools import demo_invoice, ReceivingTools
from backend.models import Claim, SKU, AuditEvent, IdempotencyKey, ReceivingSession


@pytest.fixture(scope="session", autouse=True)
def cleanup_database():
    yield
    engine.dispose()
    _directory.cleanup()


COUNTS = [
    {"sku": "SKU-OIL-1L-CTN", "accepted": "44", "damaged": "4", "short": "2"},
    {"sku": "SKU-TEA-250G-CTN", "accepted": "30", "damaged": "0", "short": "0"},
]


@pytest.fixture()
def client():
    Base.metadata.drop_all(engine)
    seed()
    with TestClient(app) as c:
        yield c


def ready(client: TestClient, billed_cartons: str = "50") -> str:
    response = client.post("/api/sessions", json={})
    assert response.status_code == 200, response.text
    sid = response.json()["id"]
    response = client.post(f"/api/sessions/{sid}/invoice", data={"use_demo": "true"})
    assert response.status_code == 200, response.text
    assert response.json()["data"]["flagged_fields"] == ["lot_number"]
    response = client.patch(
        f"/api/sessions/{sid}/invoice/verify",
        json={
            "actor": "Supervisor A",
            "fields": {
                "lot_number": "LOT-SH-26B",
                "line_items.0.quantity": billed_cartons,
            },
        },
    )
    assert response.status_code == 200, response.text
    response = client.post(
        f"/api/sessions/{sid}/damage-photo", data={"use_demo": "true"}
    )
    assert response.status_code == 200, response.text
    response = client.post(
        f"/api/sessions/{sid}/voice-turn",
        data={"transcript": "48 cartons received, usme 4 damaged hain"},
    )
    assert response.status_code == 200, response.text
    response = client.post(
        f"/api/sessions/{sid}/confirm-breakdown",
        json={"actor": "Supervisor A", "counts": COUNTS},
    )
    assert response.status_code == 200, response.text
    assert response.json()["state"] == "PENDING_MANAGER_APPROVAL"
    co_sign(client, sid)
    return sid


def co_sign(client: TestClient, sid: str) -> None:
    current = client.get(f"/api/sessions/{sid}").json()
    if current["data"].get("damage_check", {}).get("requires_clarification"):
        r = client.post(
            f"/api/sessions/{sid}/damage-clarification",
            json={
                "actor": "Supervisor",
                "explanation": "The photo shows one carton. Four damaged cartons were physically checked at the dock.",
            },
        )
        assert r.status_code == 200, r.text
    current = client.get(f"/api/sessions/{sid}").json()
    r = client.post(
        f"/api/sessions/{sid}/driver-attestation",
        json={
            "driver_name": "Ramesh Singh",
            "snapshot_hash": current["data"]["receipt_hash"],
            "method": "VOICE",
            "voice_transcript": "Haan, confirm karo",
            "consent": True,
        },
    )
    assert r.status_code == 200, r.text


def test_exact_decimal_claim():
    lines = [
        {"sku": "SKU-OIL-1L-CTN", "remaining": "50", "unit_rate": "1800.00"},
        {"sku": "SKU-TEA-250G-CTN", "remaining": "30", "unit_rate": "2400.00"},
    ]
    master = {
        "SKU-OIL-1L-CTN": {"base_uom": "CARTON", "pack_size": 12},
        "SKU-TEA-250G-CTN": {"base_uom": "CARTON", "pack_size": 40},
    }
    result = reconcile(lines, demo_invoice(), COUNTS, master)
    assert Decimal(result["total"]) == Decimal("13300.00")
    assert result["lines"][0]["components"] == {
        "SHORT_DELIVERY": "3600.00",
        "DAMAGED_GOODS": "7200.00",
        "PRICE_MISMATCH": "2500.00",
    }
    assert result["lines"][0]["backorder"] == "2"


@pytest.mark.parametrize(
    ("billed", "short_claim", "damage_claim", "total"),
    [
        ("48", "0.00", "7200.00", "9600.00"),
        ("46", "0.00", "3600.00", "5900.00"),
        ("49", "1800.00", "7200.00", "11450.00"),
        ("52", "7200.00", "7200.00", "17000.00"),
    ],
)
def test_partial_invoice_claim_commits_with_physical_backorder(
    client, billed, short_claim, damage_claim, total
):
    sid = ready(client, billed)
    match = client.get(f"/api/sessions/{sid}").json()["data"]["reconciliation"]
    line = match["lines"][0]
    assert line["short"] == line["backorder"] == "2"
    assert line["components"]["SHORT_DELIVERY"] == short_claim
    assert line["components"]["DAMAGED_GOODS"] == damage_claim
    assert match["total"] == total
    response = client.post(
        f"/api/sessions/{sid}/approve-and-commit",
        headers={"X-Idempotency-Key": "partial-invoice"},
        json={"approved_by": "Manager A"},
    )
    assert response.status_code == 200, response.text
    with SessionLocal() as db:
        claim = db.get(Claim, response.json()["claim_id"])
        assert claim.total == Decimal(total)
        assert claim.data["lines"][0]["backorder"] == "2"


def test_preexisting_incorrect_quote_requires_a_fresh_approval(client):
    sid = ready(client, "48")
    with SessionLocal.begin() as db:
        session = db.get(ReceivingSession, sid)
        old_quote = {**session.data["reconciliation"], "total": "13200.00"}
        session.data = {**session.data, "reconciliation": old_quote}

    response = client.post(
        f"/api/sessions/{sid}/approve-and-commit",
        headers={"X-Idempotency-Key": "old-quote"},
        json={"approved_by": "Manager A"},
    )
    assert response.status_code == 409
    assert "recalculated amount" in response.json()["detail"]
    with SessionLocal() as db:
        assert db.scalar(select(Claim).where(Claim.session_id == sid)) is None
        assert db.get(IdempotencyKey, "old-quote") is None


def test_concurrent_idempotency_and_resolution(client):
    sid = ready(client)

    def commit(_index):
        response = client.post(
            f"/api/sessions/{sid}/approve-and-commit",
            headers={"X-Idempotency-Key": "same-network-retry"},
            json={"approved_by": "Manager A"},
        )
        assert response.status_code == 200, response.text
        return response.json()

    with ThreadPoolExecutor(max_workers=3) as pool:
        results = list(pool.map(commit, range(3)))
    assert len({r["grn_id"] for r in results}) == 1
    assert sum(r["idempotent_replay"] for r in results) == 2
    with SessionLocal() as db:
        assert db.scalar(select(func.count()).select_from(Claim)) == 1
        assert db.scalar(select(func.count()).select_from(IdempotencyKey)) == 1
        oil = db.get(SKU, "SKU-OIL-1L-CTN")
        assert oil.sellable == Decimal("44")
        assert oil.quarantine == Decimal("4")
        assert db.get(SKU, "SKU-TEA-250G-CTN").sellable == Decimal("30")
    claim = results[0]["claim_id"]
    packet = client.get(f"/api/claims/{claim}/dispatch")
    assert packet.status_code == 200, packet.text
    assert packet.json()["erp_payload"]["amount"] == "13300.00"
    assert "Statutory GST" in packet.json()["message"]
    assert (
        client.patch(
            f"/api/claims/{claim}/status",
            json={"actor": "Manager A", "status": "CREDIT_NOTE_SETTLED"},
        ).status_code
        == 409
    )
    for status in ["SENT_TO_VENDOR", "VENDOR_DISPUTED"]:
        response = client.patch(
            f"/api/claims/{claim}/status", json={"actor": "Manager A", "status": status}
        )
        assert response.status_code == 200, response.text
    response = client.post(
        f"/api/claims/{claim}/credit-notes",
        json={"actor": "Accountant", "reference": "CN-001", "amount": "13300.00"},
    )
    assert response.status_code == 200, response.text
    assert client.get(f"/api/sessions/{sid}").json()["state"] == "RESOLVED"
    assert client.get("/api/dashboard/metrics").json()["open_claims"] == 0


def test_gate_rejects_unverified_invoice_and_missing_counts(client):
    sid = client.post("/api/sessions", json={}).json()["id"]
    assert (
        client.post(
            f"/api/sessions/{sid}/approve-and-commit", json={"approved_by": "Manager"}
        ).status_code
        == 422
    )
    assert (
        client.post(
            f"/api/sessions/{sid}/approve-and-commit",
            headers={"X-Idempotency-Key": "x"},
            json={"approved_by": "Manager"},
        ).status_code
        == 409
    )
    client.post(f"/api/sessions/{sid}/invoice", data={"use_demo": "true"})
    client.post(
        f"/api/sessions/{sid}/voice-turn",
        data={"transcript": "48 cartons received, usme 4 damaged hain"},
    )
    assert (
        client.post(
            f"/api/sessions/{sid}/confirm-breakdown",
            json={"actor": "Supervisor", "counts": COUNTS},
        ).status_code
        == 409
    )
    client.patch(
        f"/api/sessions/{sid}/invoice/verify",
        json={"actor": "Supervisor", "fields": {"lot_number": "LOT-SH-26B"}},
    )
    assert (
        client.post(
            f"/api/sessions/{sid}/confirm-breakdown",
            json={"actor": "Supervisor", "counts": COUNTS[:1]},
        ).status_code
        == 422
    )
    invalid = [{**COUNTS[0], "accepted": 44.5}, COUNTS[1]]
    assert (
        client.post(
            f"/api/sessions/{sid}/confirm-breakdown",
            json={"actor": "Supervisor", "counts": invalid},
        ).status_code
        == 422
    )


def test_invoice_confidence_preserved_and_audit_immutable(client):
    sid = ready(client)
    s = client.get(f"/api/sessions/{sid}").json()
    assert s["data"]["invoice"]["lot_number"]["confidence"] == 0.71
    assert s["data"]["invoice"]["lot_number"]["human_verified"]
    with SessionLocal() as db:
        row = db.scalar(select(AuditEvent))
        row.actor = "tampered"
        with pytest.raises(ValueError, match="immutable"):
            db.commit()


def test_wrong_pack_blocks_commit(client):
    sid = client.post("/api/sessions", json={}).json()["id"]
    client.post(f"/api/sessions/{sid}/invoice", data={"use_demo": "true"})
    client.patch(
        f"/api/sessions/{sid}/invoice/verify",
        json={
            "actor": "Supervisor",
            "fields": {"lot_number": "LOT-SH-26B", "line_items.0.pack_size": "24"},
        },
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
    response = client.post(
        f"/api/sessions/{sid}/approve-and-commit",
        headers={"X-Idempotency-Key": "wrongpack"},
        json={"approved_by": "Manager"},
    )
    assert response.status_code == 409


def test_model_cannot_self_approve(client):
    import asyncio

    sid = ready(client)
    with pytest.raises(Exception, match="Manager approval"):
        asyncio.run(
            ReceivingTools(sid).invoke(
                "commit_grn_and_claim_idempotent",
                {
                    "session_id": sid,
                    "idempotency_key": "model",
                    "approved_by": "Invented manager",
                },
            )
        )


def test_explicit_staged_voice_confirmation(client):
    sid = client.post("/api/sessions", json={}).json()["id"]
    client.post(f"/api/sessions/{sid}/invoice", data={"use_demo": "true"})
    client.patch(
        f"/api/sessions/{sid}/invoice/verify",
        json={"actor": "Supervisor", "fields": {"lot_number": "LOT-SH-26B"}},
    )
    client.post(
        f"/api/sessions/{sid}/voice-turn",
        data={"transcript": "48 received usme 4 damaged"},
    )
    # A yes without a complete staged count set cannot advance the state.
    client.post(
        f"/api/sessions/{sid}/voice-turn", data={"transcript": "Haan, confirm karo"}
    )
    assert (
        client.get(f"/api/sessions/{sid}").json()["state"]
        == "VOICE_CLARIFICATION_NEEDED"
    )
    staged = client.post(
        f"/api/sessions/{sid}/stage-voice-confirmation",
        json={"actor": "Supervisor", "counts": COUNTS},
    )
    assert staged.status_code == 200, staged.text
    result = client.post(
        f"/api/sessions/{sid}/voice-turn", data={"transcript": "Haan, confirm karo"}
    )
    assert result.status_code == 200, result.text
    assert result.json()["confirmed"]
    assert result.json()["session"]["data"]["reconciliation"]["total"] == "13300.00"


def test_trace_websocket_and_key_scope(client):
    sid = ready(client)
    with client.websocket_connect(f"/ws/live/{sid}") as websocket:
        assert websocket.receive_json()["mode"] == "replay"
        websocket.send_json({"type": "subscribe"})
        websocket.send_json({"type": "ping"})
        assert websocket.receive_json()["type"] == "pong"
    first = client.post(
        f"/api/sessions/{sid}/approve-and-commit",
        headers={"X-Idempotency-Key": "shared"},
        json={"approved_by": "Manager"},
    )
    assert first.status_code == 200
    other = client.post("/api/sessions", json={"po_id": "PO-2026-8855"}).json()["id"]
    assert (
        client.post(
            f"/api/sessions/{other}/approve-and-commit",
            headers={"X-Idempotency-Key": "shared"},
            json={"approved_by": "Manager"},
        ).status_code
        == 409
    )


def test_database_audit_trigger_blocks_raw_updates(client):
    from sqlalchemy import text
    from sqlalchemy.exc import DatabaseError

    client.post("/api/sessions", json={})
    with engine.begin() as connection:
        with pytest.raises(DatabaseError, match="immutable"):
            connection.execute(text("UPDATE audit_events SET actor='tampered'"))
