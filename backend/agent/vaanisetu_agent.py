import json
import re
from google.genai import types
from fastapi import HTTPException
from backend.agent.tools import ReceivingTools, client, PERSONA
from backend.config import settings
from backend.database import SessionLocal
from backend.services import get_session, lock_receiving_session, open_po_lines
from backend.models import PurchaseOrder


class VaaniSetuCoordinator:
    def __init__(self, session_id: str) -> None:
        self.sid = session_id
        self.tools = ReceivingTools(session_id)

    async def turn(
        self, transcript: str, audio: bytes | None = None, mime: str = "audio/webm"
    ) -> dict:
        with SessionLocal() as db:
            session = get_session(db, self.sid)
            state, data = session.state, session.data
            po = db.get(PurchaseOrder, session.po_id)
            po_lines = open_po_lines(po.lines)
        await self.tools.trace(
            "LIVE VOICE",
            "supervisor_utterance",
            {"text": transcript, "audio_uploaded": bool(audio)},
        )
        from backend.services import explicit_voice_confirmation, confirm_counts

        if (
            state == "VOICE_CLARIFICATION_NEEDED"
            and explicit_voice_confirmation(transcript)
            and data.get("pending_voice_counts")
        ):
            confirm_counts(
                self.sid,
                data["pending_voice_counts"],
                "Supervisor voice confirmation",
                staged_revision=data.get("voice_stage_revision", 0),
            )
            await self.tools.invoke("run_3way_reconciliation", {"session_id": self.sid})
            text = "Haan, confirmed. All staged SKU counts are locked. The exact three-way match is ready for manager approval."
            with SessionLocal.begin() as db:
                session = lock_receiving_session(db, self.sid)
                session.data = {
                    **session.data,
                    "conversation": [
                        *session.data.get("conversation", []),
                        {"role": "user", "text": transcript},
                        {"role": "model", "text": text},
                    ],
                }
            return {"text": text, "confirmed": True}
        if settings.demo:
            if not po_lines:
                raise HTTPException(409, "This PO has no outstanding cartons")
            if audio:
                raise HTTPException(
                    409,
                    "Audio transcription requires Gemini credentials; use the text replay",
                )
            lower = transcript.casefold()
            correction = re.search(
                r"(?:\b\d+\s*(?:nahi|nahin|नहीं)|\bnot\s+\d+)\s*[,;:–-]?\s*(\d+)\s+(?:cartons?\s+)?(?:damaged|broken|toot)",
                lower,
            )
            if not correction and state not in (
                "INVOICE_EXTRACTED",
                "VOICE_CLARIFICATION_NEEDED",
            ):
                raise HTTPException(409, "Extract an invoice before voice intake")
            if explicit_voice_confirmation(transcript):
                return {
                    "text": "Review and stage every SKU count first, then say Haan, confirm karo.",
                    "confirmation_requested": True,
                }
            from backend.models import SKU
            from decimal import Decimal

            with SessionLocal() as db:
                names = {
                    line["sku"]: db.get(SKU, line["sku"]).name for line in po_lines
                }
            explicit_sku = next(
                (line["sku"] for line in po_lines if line["sku"].casefold() in lower),
                None,
            )
            if not explicit_sku:
                marker = (
                    "TEA"
                    if any(w in lower for w in ("tea", "chai", "assam"))
                    else "500ML"
                    if re.search(r"\b500\s*[- ]?\s*ml\b|\bhalf litre\b", lower)
                    else "OIL-1L"
                    if re.search(r"\b1\s*[- ]?\s*(?:litre|liter|l)\b", lower)
                    or (
                        not correction
                        and any(w in lower for w in ("oil", "mustard", "tel"))
                    )
                    else ""
                )
                explicit_sku = next(
                    (
                        line["sku"]
                        for line in po_lines
                        if marker and marker in line["sku"]
                    ),
                    None,
                )
            if correction and not explicit_sku:
                raise HTTPException(422, "Name the exact SKU or pack size to correct")
            target = next(
                (line for line in po_lines if line["sku"] == explicit_sku), None
            ) or next(
                (
                    line
                    for line in po_lines
                    if line["sku"] not in data.get("proposals", {})
                ),
                po_lines[0],
            )
            numbers = [
                int(n) for n in re.findall(r"(?<![\w-])\d+(?![\w-])", transcript)
            ]
            if correction:
                received, damaged = None, int(correction.group(1))
            elif "baaki dono cartons aa gaye" in lower:
                received, damaged = 2, 0
            elif any(
                word in lower
                for word in ("pura", "full delivery", "all received", "sab aaya")
            ):
                received, damaged = int(target["remaining"]), 0
            elif numbers:
                received, damaged = numbers[0], numbers[1] if len(numbers) > 1 else 0
            else:
                raise HTTPException(
                    422,
                    f"Tell me received and damaged quantities for {names[target['sku']]}; say 'pura aaya' for a complete delivery",
                )
            await self.tools.invoke(
                "lookup_open_purchase_orders", {"vendor_name_or_po": po.id}
            )
            proposal = await self.tools.invoke(
                "detect_quantity_ambiguity_and_propose_breakdown",
                {
                    "po_qty": int(target["remaining"]),
                    "spoken_received": received,
                    "spoken_damaged": damaged,
                    "raw_utterance": transcript
                    + (" including 0 damaged" if damaged == 0 else ""),
                    "sku": target["sku"],
                    "correction": bool(correction),
                },
            )
            text = f"{names[target['sku']]}: {proposal['accepted']} accepted, {proposal['damaged']} quarantine, {proposal['short']} missing. Supervisor confirmation abhi baaki hai."
            if correction and proposal.get("unchanged"):
                text += " These counts already match the current receipt."
            elif correction:
                text += " Correction saved. Review the new counts before confirming. Stage them again if using voice confirmation."
            if proposal["pending_skus"]:
                upcoming = proposal["pending_skus"][0]
                text += f" Ab {names[upcoming]} confirm karein — pura aaya, ya kuch kam/damaged hai?"
            else:
                text += " Sab SKU proposals ready. Review every line and confirm the breakdown."
            for ordered in po_lines:
                inv = next(
                    (
                        line
                        for line in data.get("invoice", {}).get("line_items", [])
                        if line["sku"]["value"] == ordered["sku"]
                    ),
                    None,
                )
                if inv and Decimal(str(inv["unit_rate"]["value"])) > Decimal(
                    ordered["unit_rate"]
                ):
                    text += f" Rate alert: {names[ordered['sku']]}, invoice INR {inv['unit_rate']['value']} vs PO INR {ordered['unit_rate']}."
            with SessionLocal() as db:
                fusion = get_session(db, self.sid).data.get("damage_check", {})
            if fusion.get("requires_clarification"):
                text += " Photo aur voice count match nahi kar rahe. Kya photo sirf damaged stock ka ek hissa dikhata hai? Please record a clarification."

        else:
            # Build an ADK definition for the exact same seven tools and guardrail.
            self.tools.adk_agent()
            history = [
                types.Content(
                    role=row["role"], parts=[types.Part.from_text(text=row["text"])]
                )
                for row in data.get("conversation", [])[-12:]
            ]
            user_parts = [
                types.Part.from_text(
                    text=transcript or "Listen to the supervisor audio."
                )
            ]
            if audio:
                user_parts.append(types.Part.from_bytes(data=audio, mime_type=mime))
            history.append(types.Content(role="user", parts=user_parts))
            config = types.GenerateContentConfig(
                system_instruction=PERSONA
                + f"\nCurrent session: {self.sid}. State: {state}. Open PO: {json.dumps(po_lines)}. SKU proposals: {json.dumps(data.get('proposals', {}))}. Damage verification: {json.dumps(data.get('damage_check', {}))}",
                tools=[types.Tool(function_declarations=self.tools.declarations())],
                automatic_function_calling=types.AutomaticFunctionCallingConfig(
                    disable=True
                ),
            )
            text = ""
            for _ in range(12):
                response = await client().aio.models.generate_content(
                    model=settings.gemini_agent_model, contents=history, config=config
                )
                if not response.candidates or not response.candidates[0].content:
                    raise HTTPException(502, "Gemini returned no candidate")
                content = response.candidates[0].content
                history.append(content)
                calls = [
                    p.function_call for p in content.parts or [] if p.function_call
                ]
                if not calls:
                    text = response.text or "Please review the dock confirmation card."
                    break
                responses = []
                for call in calls:
                    try:
                        result = await self.tools.invoke(
                            call.name, dict(call.args or {})
                        )
                    except Exception as exc:
                        result = {"error": str(exc)}
                    responses.append(
                        types.Part.from_function_response(
                            name=call.name, response=result
                        )
                    )
                history.append(types.Content(role="tool", parts=responses))
            if not text:
                raise HTTPException(
                    502, "Agent tool-call budget exhausted; review trace and retry"
                )
        with SessionLocal.begin() as db:
            session = lock_receiving_session(db, self.sid)
            session.data = {
                **session.data,
                "conversation": [
                    *session.data.get("conversation", []),
                    {"role": "user", "text": transcript or "[Audio recording]"},
                    {"role": "model", "text": text},
                ],
            }
        return {"text": text, "mode": "replay" if settings.demo else "gemini"}
