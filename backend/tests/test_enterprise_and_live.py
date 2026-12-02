import asyncio
import base64
from contextlib import asynccontextmanager
from types import SimpleNamespace

import httpx
from google.genai import types

from backend.tests import test_reconciliation_and_idempotency as receiving
from enterprise_agent import agent

client = receiving.client


def test_registered_agent_reads_committed_sample_with_its_own_identity(
    client, monkeypatch
):
    from backend.config import settings
    from backend.routes import enterprise

    sid = receiving.ready(client, "48")
    committed = client.post(
        f"/api/sessions/{sid}/approve-and-commit",
        headers={"X-Idempotency-Key": "enterprise-review"},
        json={"approved_by": "Manager A"},
    ).json()
    path = f"/api/enterprise/receipts/{sid}"
    assert client.get(path).status_code == 404

    origin = "https://vaanisetu-test.run.app"
    account = "receipt-review@example.iam.gserviceaccount.com"
    monkeypatch.setattr(settings, "enterprise_agent_audience", origin)
    monkeypatch.setattr(settings, "enterprise_agent_service_account", account)
    monkeypatch.setattr(settings, "operations_access_key", "test-operator-key")
    assert client.get(f"/api/sessions/{sid}").status_code == 401
    assert client.get(path).status_code == 401

    def verify(token, _request, *, audience):
        assert audience == origin
        if token == "invalid":
            raise ValueError("invalid token")
        email = account if token == "app-token" else "other@example.com"
        return {"email": email, "email_verified": True}

    monkeypatch.setattr(enterprise.id_token, "verify_oauth2_token", verify)
    assert (
        client.get(path, headers={"Authorization": "Bearer invalid"}).status_code == 401
    )
    assert (
        client.get(path, headers={"Authorization": "Bearer other"}).status_code == 403
    )

    def fetch_token(_request, audience):
        assert audience == origin
        return "app-token"

    def fetch_receipt(url, *, headers, timeout):
        assert url == origin + path
        assert headers["X-Serverless-Authorization"] == "Bearer app-token"
        response = client.get(path, headers=headers)
        return httpx.Response(
            response.status_code,
            json=response.json(),
            request=httpx.Request("GET", url),
        )

    monkeypatch.setenv("VAANISETU_DOCK_URL", origin)
    monkeypatch.setattr(agent, "fetch_id_token", fetch_token)
    monkeypatch.setattr(agent.httpx, "get", fetch_receipt)
    tools = agent.build_agent().tools
    assert tools == [
        agent.review_receiving_session,
        agent.list_receiving_exceptions,
        agent.list_pending_backorders,
    ]
    record = tools[0](sid)
    assert record["grn_id"] == committed["grn_id"]
    assert record["claim_id"] == committed["claim_id"]
    assert record["claim_review"]["total"] == "9600.00"
    assert record["claim_status"] == "DRAFT"
    assert "driver_attestation" not in record and "evidence" not in record


def test_enterprise_exception_queue_follows_the_active_gate(client, monkeypatch):
    from backend.config import settings
    from backend.routes import enterprise

    origin = "https://vaanisetu-test.run.app"
    account = "receipt-review@example.iam.gserviceaccount.com"
    monkeypatch.setattr(settings, "enterprise_agent_audience", origin)
    monkeypatch.setattr(settings, "enterprise_agent_service_account", account)
    monkeypatch.setattr(
        enterprise.id_token,
        "verify_oauth2_token",
        lambda *_args, **_kw: {
            "email": account,
            "email_verified": True,
        },
    )
    endpoint = "/api/enterprise/receipts/exceptions"
    assert client.get(endpoint).status_code == 401
    headers = {"Authorization": "Bearer app-token"}
    sid = client.post("/api/sessions", json={}).json()["id"]
    path = f"/api/sessions/{sid}"
    assert client.post(f"{path}/invoice", data={"use_demo": "true"}).is_success
    assert client.patch(
        f"{path}/invoice/verify",
        json={"actor": "Test", "fields": {"lot_number": "LOT-SH-26B"}},
    ).is_success
    assert client.post(f"{path}/damage-photo", data={"use_demo": "true"}).is_success
    assert client.post(
        f"{path}/voice-turn",
        data={"transcript": "48 cartons aaye, usme 4 damaged hain"},
    ).is_success
    (item,) = client.get(endpoint, headers=headers).json()["exceptions"]
    assert item["next_owner"] == "Dock supervisor"
    assert item["dock_url"] == f"{origin}/?session={sid}"
    assert client.post(
        f"{path}/confirm-breakdown", json={"actor": "Test", "counts": receiving.COUNTS}
    ).is_success
    assert client.post(
        f"{path}/damage-clarification",
        json={
            "actor": "Test",
            "explanation": "The photo shows one of the damaged cartons.",
        },
    ).is_success
    assert (
        client.get(endpoint, headers=headers).json()["exceptions"][0]["next_owner"]
        == "Driver"
    )
    receiving.co_sign(client, sid)
    monkeypatch.setenv("VAANISETU_DOCK_URL", origin)
    monkeypatch.setattr(agent, "fetch_id_token", lambda *_args: "app-token")
    monkeypatch.setattr(
        agent.httpx,
        "get",
        lambda url, **_kw: httpx.Response(
            200,
            json=client.get(endpoint, headers=headers).json(),
            request=httpx.Request("GET", url),
        ),
    )
    assert (
        agent.list_receiving_exceptions()["exceptions"][0]["next_owner"]
        == "Operations manager"
    )
    assert client.post(
        f"{path}/approve-and-commit",
        json={"approved_by": "Test"},
        headers={"X-Idempotency-Key": "queue"},
    ).is_success
    assert client.get(endpoint, headers=headers).json()["exceptions"] == []


def test_spoken_correction_invalidates_staged_and_unsigned_reviews(client):
    sid = client.post("/api/sessions", json={"po_id": "PO-2026-8860"}).json()["id"]
    path = f"/api/sessions/{sid}"
    assert client.post(f"{path}/invoice", data={"use_demo": "true"}).is_success
    assert client.patch(
        f"{path}/invoice/verify",
        json={"actor": "Test", "fields": {"lot_number": "LOT-SH-26B"}},
    ).is_success
    assert client.post(f"{path}/damage-photo", data={"use_demo": "true"}).is_success

    def say(text):
        return client.post(f"{path}/voice-turn", data={"transcript": text})

    for text in (
        "48 cartons aaye, usme 4 damaged hain",
        "Tea pura aaya",
        "500ml oil pura aaya",
    ):
        assert say(text).is_success
    state = client.get(path).json()["data"]
    counts = lambda data: [
        {key: row[key] for key in ("sku", "accepted", "damaged", "short")}
        for row in data["proposals"].values()
    ]
    stage = {
        "actor": "Test",
        "counts": counts(state),
        "count_revision": state["count_revision"],
    }
    assert client.post(f"{path}/stage-voice-confirmation", json=stage).is_success
    assert say("4 nahi, 2 damaged hain").status_code == 422
    response = say("Ruko, 4 nahi, 2 damaged hain. Ye 1-litre oil ka count hai.")
    assert response.is_success, response.text
    session = response.json()["session"]
    data = session["data"]
    assert data["pending_voice_counts"] is None
    assert data["voice_correction"]["before_claim"] == "13300.00"
    assert data["voice_correction"]["after_claim"] == "9700.00"
    assert (
        data["proposals"]["SKU-TEA-250G-CTN"] == state["proposals"]["SKU-TEA-250G-CTN"]
    )
    assert any(a["action"] == "VOICE_COUNTS_CORRECTED" for a in session["audit"])
    assert say("Haan, confirm karo").json()["confirmation_requested"]
    assert client.post(f"{path}/confirm-breakdown", json=stage).status_code == 409

    stage = {**stage, "counts": counts(data), "count_revision": data["count_revision"]}
    assert client.post(f"{path}/stage-voice-confirmation", json=stage).is_success
    assert say("Haan, confirm karo").json()["confirmed"]
    assert client.get(path).json()["data"]["reconciliation"]["total"] == "9700.00"
    replay = say("2 nahi, 3 damaged hain. 1 litre oil.").json()["session"]
    assert replay["state"] == "VOICE_CLARIFICATION_NEEDED"
    assert "reconciliation" not in replay["data"]
    assert client.post(
        f"{path}/confirm-breakdown",
        json={"actor": "Test", "counts": counts(replay["data"])},
    ).is_success
    receiving.co_sign(client, sid)
    assert say("3 nahi, 2 damaged hain. 1 litre oil.").status_code == 409


def test_pcm_voice_correction_reaches_the_persisted_quantity_tool(client, monkeypatch):
    from backend.agent import live
    from backend.config import settings

    sid = client.post("/api/sessions", json={"po_id": "PO-2026-8860"}).json()["id"]
    assert client.post(
        f"/api/sessions/{sid}/invoice", data={"use_demo": "true"}
    ).is_success
    pcm = b"\x01\x00" * 160

    @asynccontextmanager
    async def connect(*, model, config):
        heard = asyncio.Queue()
        turns = iter(
            [
                (
                    "initial",
                    {
                        "spoken_received": 48,
                        "spoken_damaged": 4,
                        "raw_utterance": "48 cartons aaye, usme 4 damaged hain",
                    },
                ),
                (
                    "correction",
                    {
                        "spoken_damaged": 2,
                        "raw_utterance": "4 nahi, 2 damaged hain. 1 litre oil.",
                        "correction": True,
                    },
                ),
            ]
        )

        async def send_realtime_input(*, audio):
            assert audio.data == pcm
            assert audio.mime_type == "audio/pcm;rate=16000"
            await heard.put(None)

        async def receive():
            for turn_id, args in turns:
                await heard.get()
                yield types.LiveServerMessage(
                    tool_call=types.LiveServerToolCall(
                        function_calls=[
                            types.FunctionCall(
                                id=turn_id,
                                name="detect_quantity_ambiguity_and_propose_breakdown",
                                args={"po_qty": 50, "sku": "SKU-OIL-1L-CTN", **args},
                            )
                        ]
                    )
                )
            await asyncio.Future()

        async def send_tool_response(*, function_responses):
            result = function_responses[0]
            assert (
                result.response["accepted"]
                == {"initial": 44, "correction": 46}[result.id]
            )

        assert any(
            tool.name == "detect_quantity_ambiguity_and_propose_breakdown"
            for tool in config.tools[0].function_declarations
        )
        yield SimpleNamespace(
            receive=receive,
            send_realtime_input=send_realtime_input,
            send_tool_response=send_tool_response,
        )

    monkeypatch.setattr(settings, "gemini_api_key", "test-provider-key")
    monkeypatch.setattr(
        live,
        "client",
        lambda **_kwargs: SimpleNamespace(
            aio=SimpleNamespace(live=SimpleNamespace(connect=connect))
        ),
    )
    with client.websocket_connect(f"/ws/live/{sid}") as ws:
        assert ws.receive_json()["mode"] == "gemini"
        ws.send_json({"type": "start"})
        for accepted in (44, 46):
            ws.send_json({"type": "audio", "data": base64.b64encode(pcm).decode()})
            for _ in range(8):
                event = ws.receive_json()
                assert event["type"] != "error", event
                if event["type"] == "trace" and event["trace"]["kind"] == "TOOL RESULT":
                    assert event["trace"]["detail"]["result"]["accepted"] == accepted
                    break
            else:
                raise AssertionError("Gemini Live tool result did not reach the trace")

    record = client.get(f"/api/sessions/{sid}").json()
    assert record["state"] == "VOICE_CLARIFICATION_NEEDED"
    proposal = record["data"]["proposals"]["SKU-OIL-1L-CTN"]
    assert (proposal["accepted"], proposal["damaged"], proposal["short"]) == (46, 2, 2)
