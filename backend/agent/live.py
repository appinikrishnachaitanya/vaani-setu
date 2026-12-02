import asyncio
import base64
import json
from fastapi import HTTPException, WebSocket, WebSocketDisconnect
from google.genai import types
from backend.config import settings
from backend.agent.tools import ReceivingTools, client, PERSONA
from backend.agent.vaanisetu_agent import VaaniSetuCoordinator
from backend.events import hub
from backend.database import SessionLocal
from backend.services import get_session, lock_receiving_session, open_po_lines


async def live_bridge(ws: WebSocket, sid: str) -> None:
    from backend.security import operator_authenticated

    if not operator_authenticated(ws.cookies.get("operator_session", "")):
        await ws.close(code=1008)
        return
    await ws.accept()
    try:
        with SessionLocal() as db:
            get_session(db, sid)
    except Exception:
        await ws.close(code=1008)
        return
    hub.clients[sid].add(ws)
    tools = ReceivingTools(sid)
    try:
        await hub.send(
            ws,
            {
                "type": "connected",
                "mode": "replay" if settings.demo else "gemini",
                "input_rate": 16000,
                "output_rate": 24000,
            },
        )
        # Trace-only sockets never consume a paid Gemini Live session.
        first = await ws.receive_json()
        if first.get("type") == "subscribe" or settings.demo:
            while True:
                message = await ws.receive_json()
                if message.get("type") == "text":
                    result = await VaaniSetuCoordinator(sid).turn(message["text"])
                    await hub.send(ws, {"type": "assistant", **result})
                elif message.get("type") == "ping":
                    await hub.send(ws, {"type": "pong"})
        else:
            from backend.models import PurchaseOrder

            with SessionLocal() as db:
                active = get_session(db, sid)
                po = db.get(PurchaseOrder, active.po_id)
                context = {
                    "po_id": po.id,
                    "lines": open_po_lines(po.lines),
                    "proposals": active.data.get("proposals", {}),
                    "damage_check": active.data.get("damage_check", {}),
                }
            config = types.LiveConnectConfig(
                response_modalities=["AUDIO"],
                system_instruction=PERSONA
                + f" Current session ID: {sid}. Verified application context: {json.dumps(context)}",
                input_audio_transcription=types.AudioTranscriptionConfig(),
                output_audio_transcription=types.AudioTranscriptionConfig(),
                tools=[types.Tool(function_declarations=tools.declarations())],
            )
            async with client(live=True).aio.live.connect(
                model=settings.gemini_live_model, config=config
            ) as live:

                async def upstream() -> None:
                    while True:
                        event = await ws.receive_json()
                        if event.get("type") == "audio":
                            raw = base64.b64decode(event["data"], validate=True)
                            if len(raw) > 65536:
                                raise ValueError("Audio chunk exceeds limit")
                            await live.send_realtime_input(
                                audio=types.Blob(
                                    data=raw, mime_type="audio/pcm;rate=16000"
                                )
                            )
                        elif event.get("type") == "text":
                            await live.send_realtime_input(text=event["text"])

                async def downstream() -> None:
                    heard = ""
                    while True:
                        async for response in live.receive():
                            if response.data:
                                await hub.send(
                                    ws,
                                    {
                                        "type": "audio",
                                        "data": base64.b64encode(
                                            response.data
                                        ).decode(),
                                    },
                                )
                            content = response.server_content
                            if content:
                                if content.interrupted:
                                    await hub.send(ws, {"type": "interrupted"})
                                for role, transcription in [
                                    ("user", content.input_transcription),
                                    ("model", content.output_transcription),
                                ]:
                                    if transcription and transcription.text:
                                        if role == "user":
                                            heard += transcription.text
                                            if transcription.finished:
                                                from backend.services import (
                                                    explicit_voice_confirmation,
                                                )

                                                if explicit_voice_confirmation(heard):
                                                    try:
                                                        result = (
                                                            await VaaniSetuCoordinator(
                                                                sid
                                                            ).turn(heard)
                                                        )
                                                    except HTTPException as exc:
                                                        result = {
                                                            "text": str(exc.detail)
                                                        }
                                                    await hub.send(
                                                        ws,
                                                        {"type": "assistant", **result},
                                                    )
                                                heard = ""
                                        await hub.send(
                                            ws,
                                            {
                                                "type": "transcript",
                                                "role": role,
                                                "text": transcription.text,
                                            },
                                        )
                                        await tools.trace(
                                            "LIVE VOICE",
                                            role,
                                            {"text": transcription.text},
                                        )
                                        with SessionLocal.begin() as db:
                                            session = lock_receiving_session(db, sid)
                                            session.data = {
                                                **session.data,
                                                "conversation": [
                                                    *session.data.get(
                                                        "conversation", []
                                                    ),
                                                    {
                                                        "role": role,
                                                        "text": transcription.text,
                                                    },
                                                ],
                                            }
                            if response.tool_call:
                                results = []
                                for call in response.tool_call.function_calls:
                                    try:
                                        result = await tools.invoke(
                                            call.name, dict(call.args or {})
                                        )
                                    except Exception as exc:
                                        result = {"error": str(exc)}
                                    results.append(
                                        types.FunctionResponse(
                                            id=call.id, name=call.name, response=result
                                        )
                                    )
                                await live.send_tool_response(
                                    function_responses=results
                                )

                tasks = [
                    asyncio.create_task(upstream()),
                    asyncio.create_task(downstream()),
                ]
                try:
                    done, _ = await asyncio.wait(
                        tasks, return_when=asyncio.FIRST_COMPLETED
                    )
                    for task in done:
                        task.result()
                finally:
                    for task in tasks:
                        task.cancel()
                    await asyncio.gather(*tasks, return_exceptions=True)
    except WebSocketDisconnect:
        pass
    except Exception as exc:
        try:
            await hub.send(ws, {"type": "error", "message": str(exc), "fallback": True})
        except Exception:
            pass
    finally:
        hub.remove(sid, ws)
