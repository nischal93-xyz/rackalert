"""Server-Sent Events stream of alarm + telemetry updates."""

from __future__ import annotations

import asyncio
import json
import time

from fastapi import APIRouter, Request
from fastapi.responses import StreamingResponse

from .alarms import Runtime
from .deps import CurrentUser

router = APIRouter(prefix="/api", tags=["stream"])

HEARTBEAT_S = 15


def _sse(event: dict) -> str:
    return f"event: {event.get('type', 'message')}\ndata: {json.dumps(event, default=str)}\n\n"


@router.get("/stream")
async def stream(request: Request, rt: Runtime, _: CurrentUser) -> StreamingResponse:
    async def gen():
        async with rt.hub.subscribe() as q:
            snap = rt.snapshot()
            yield "retry: 2000\n\n"
            yield _sse({"type": "snapshot", **snap, "emitted_ts": time.time()})
            while True:
                if await request.is_disconnected():
                    break
                try:
                    ev = await asyncio.wait_for(q.get(), timeout=HEARTBEAT_S)
                except TimeoutError:
                    yield ": keep-alive\n\n"
                    continue
                if ev.get("type") == "resync":
                    ev = {"type": "snapshot", **rt.snapshot(), "emitted_ts": time.time()}
                yield _sse(ev)

    return StreamingResponse(
        gen(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache, no-transform", "X-Accel-Buffering": "no"},
    )
