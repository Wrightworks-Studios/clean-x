"""Server-Sent Events endpoint for live refresh and Jev backfill progress."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from fastapi.responses import StreamingResponse

from ..auth import get_current_user
from ..events import EventBus

router = APIRouter(prefix="/api/events", tags=["events"])


@router.get("")
async def event_stream(
    request: Request,
    user: dict = Depends(get_current_user),
) -> StreamingResponse:
    events: EventBus = request.app.state.events
    return StreamingResponse(
        events.subscribe(user["id"]),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )
