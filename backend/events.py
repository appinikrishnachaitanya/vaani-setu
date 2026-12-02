import asyncio
from collections import defaultdict
from fastapi import WebSocket


class EventHub:
    def __init__(self) -> None:
        self.clients: dict[str, set[WebSocket]] = defaultdict(set)
        self.locks: dict[WebSocket, asyncio.Lock] = {}

    async def send(self, ws: WebSocket, payload: dict) -> None:
        async with self.locks.setdefault(ws, asyncio.Lock()):
            await ws.send_json(payload)

    async def broadcast(self, session_id: str, payload: dict) -> None:
        for ws in tuple(self.clients[session_id]):
            try:
                await self.send(ws, payload)
            except Exception:
                self.remove(session_id, ws)

    def remove(self, session_id: str, ws: WebSocket) -> None:
        self.clients[session_id].discard(ws)
        self.locks.pop(ws, None)


hub = EventHub()
