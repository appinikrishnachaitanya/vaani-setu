"""A mission projection over persisted facts; never invent an agent's private reasoning."""

from backend.models import ReceivingSession, PurchaseOrder
from backend.services import open_po_lines


def mission_snapshot(session: ReceivingSession, po: PurchaseOrder) -> dict:
    data = session.data
    proposed = set(data.get("proposals", {}))
    confirmed = {row["sku"] for row in data.get("counts", [])}
    pending = [
        row["sku"]
        for row in open_po_lines(po.lines)
        if row["sku"] not in proposed | confirmed
    ]
    receipt_only = session.state == "COMMITTED_GRN"
    lines = data.get("reconciliation", {}).get("lines", [])
    exceptions = sum(
        1 for row in lines for flag in row["flags"] if flag != "PARTIAL_DELIVERY"
    )
    gates = []
    if not data.get("invoice_verified"):
        gates.append("Verify invoice fields")
    if not data.get("counts"):
        gates.append("Confirm every SKU dock count")
    if data.get("damage_check", {}).get("requires_clarification"):
        gates.append("Clarify photo and voice mismatch")
    if not data.get("driver_attestation"):
        gates.append("Obtain driver co-signature")
    if not data.get("commit"):
        gates.append("Obtain manager approval")
    steps = [
        {
            "name": "Plan",
            "done": True,
            "detail": f"Reconcile {len(po.lines)} SKU lines against verified supplier evidence",
        },
        {
            "name": "Tool use",
            "done": bool(data.get("invoice")),
            "detail": "PO lookup, structured vision and deterministic reconciliation",
        },
        {
            "name": "Clarification",
            "done": bool(data.get("counts"))
            and not data.get("damage_check", {}).get("requires_clarification"),
            "detail": f"{len(pending)} SKU lines still need an explicit voice proposal"
            if pending
            else "Every SKU proposed or supervisor-confirmed",
        },
        {
            "name": "Human gate",
            "done": not gates or bool(data.get("commit")),
            "detail": " · ".join(gates) or "Policies satisfied",
        },
        {
            "name": "Execution",
            "done": bool(data.get("commit")),
            "detail": data.get("commit", {}).get(
                "grn_id", "Inventory remains unchanged until approval"
            ),
        },
        {
            "name": "Vendor resolution",
            "done": receipt_only or session.state == "RESOLVED",
            "detail": "Clean receipt recorded"
            if receipt_only
            else data.get("vendor_response", {}).get(
                "decision", "Awaiting vendor response"
            ),
        },
    ]
    return {
        "objective": f"Close {po.id} without overpaying",
        "exceptions": exceptions,
        "pending_skus": pending,
        "gates": gates,
        "steps": steps,
        "status": "Receipt committed"
        if receipt_only
        else "Resolved"
        if session.state == "RESOLVED"
        else "Committed · awaiting resolution"
        if data.get("commit")
        else gates[0]
        if gates
        else "Ready to execute",
        "policy_enforced": True,
    }
