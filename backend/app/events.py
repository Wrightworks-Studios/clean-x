"""Per-user Server-Sent Events (SSE) pub/sub bus for live refresh and backfill progress."""

from __future__ import annotations

import asyncio
import json
from collections import defaultdict
from typing import Any, AsyncIterator

from .db import utc_now_iso


class EventBus:
    """In-memory per-user async pub/sub event bus."""

    def __init__(self) -> None:
        self._subscribers: dict[str, set[asyncio.Queue[dict[str, Any]]]] = defaultdict(set)

    async def publish(self, user_id: str, event_type: str, data: dict[str, Any]) -> None:
        queues = list(self._subscribers.get(user_id, ()))
        if not queues:
            return
        payload = {
            "type": event_type,
            "data": data,
            "timestamp": utc_now_iso(),
        }
        for q in queues:
            try:
                q.put_nowait(payload)
            except asyncio.QueueFull:
                try:
                    q.get_nowait()
                except asyncio.QueueEmpty:
                    pass
                try:
                    q.put_nowait(payload)
                except asyncio.QueueFull:
                    pass

    async def subscribe(self, user_id: str) -> AsyncIterator[str]:
        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=100)
        self._subscribers[user_id].add(queue)
        try:
            yield self._format_sse("connected", {"ok": True, "timestamp": utc_now_iso()})
            while True:
                try:
                    event = await asyncio.wait_for(queue.get(), timeout=20.0)
                    yield self._format_sse(event["type"], event["data"])
                except asyncio.TimeoutError:
                    yield ": keepalive\n\n"
        finally:
            self._subscribers[user_id].discard(queue)
            if not self._subscribers[user_id]:
                self._subscribers.pop(user_id, None)

    @staticmethod
    def _format_sse(event_type: str, data: dict[str, Any]) -> str:
        return f"event: {event_type}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"
