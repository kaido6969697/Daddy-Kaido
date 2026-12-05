"""SSE broadcaster for event bus."""

from __future__ import annotations

import asyncio
import json
from typing import AsyncGenerator, Any

from fastapi import Request
from fastapi.responses import StreamingResponse


class EventBus:
    def __init__(self) -> None:
        self._queues: list[asyncio.Queue[str]] = []
        self.queue: list[str] = []

    def publish(self, event: str, data: dict[str, Any]) -> None:
        msg = f"event: {event}\ndata: {json.dumps(data)}\n\n"
        try:
            self.queue.append(msg)
        except Exception:
            pass
        for q in self._queues:
            try:
                q.put_nowait(msg)
            except Exception:
                pass

    async def stream(self, request: Request) -> AsyncGenerator[str, None]:
        q: asyncio.Queue[str] = asyncio.Queue()
        self._queues.append(q)
        try:
            while True:
                if await request.is_disconnected():
                    break
                try:
                    msg = await asyncio.wait_for(q.get(), timeout=15.0)
                    yield msg
                except asyncio.TimeoutError:
                    yield ": heartbeat\n\n"
        finally:
            try:
                self._queues.remove(q)
            except ValueError:
                pass


event_bus = EventBus()


def sse_response(request: Request) -> StreamingResponse:
    return StreamingResponse(event_bus.stream(request), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})
