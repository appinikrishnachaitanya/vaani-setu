from fastapi.testclient import TestClient

from backend.tests import test_reconciliation_and_idempotency as receiving


def test_empty_real_workspace_imports_po_and_rejects_sample_evidence(monkeypatch):
    from backend.config import settings
    from backend.database import Base, SessionLocal
    from backend.main import app
    from backend.models import PurchaseOrder

    monkeypatch.setattr(settings, "enable_sample_data", False)
    Base.metadata.drop_all(receiving.engine)
    payload = {
        "suppliers": [
            {
                "id": "S-42",
                "name": "Receiving Test Supplier",
                "gstin": "27AABCS1429B1Z5",
            }
        ],
        "skus": [{"id": "X-32", "name": "Box 32", "pack_size": 12}],
        "purchase_orders": [
            {
                "id": "B-333",
                "vendor_id": "S-42",
                "lines": [{"sku": "X-32", "quantity": 5, "unit_rate": "11.25"}],
            }
        ],
    }
    with TestClient(app) as client:
        assert client.get("/api/config").json()["samples_enabled"] is False
        assert client.get("/api/pos").json()["purchase_orders"] == []
        endpoint = "/api/receiving-data/import"
        assert (
            client.post(endpoint, json=payload).json()["created"]["purchase_orders"]
            == 1
        )
        with SessionLocal.begin() as db:
            po = db.get(PurchaseOrder, "B-333")
            po.lines = [{**po.lines[0], "remaining": "2"}]
        assert (
            client.post(endpoint, json=payload).json()["created"]["purchase_orders"]
            == 0
        )
        po = client.get("/api/pos").json()["purchase_orders"][0]
        assert po["id"] == "B-333" and po["lines"][0]["remaining"] == "2"
        sid = client.post("/api/sessions", json={"po_id": "B-333"}).json()["id"]
        assert (
            client.post(
                f"/api/sessions/{sid}/invoice", data={"use_demo": "true"}
            ).status_code
            == 404
        )
