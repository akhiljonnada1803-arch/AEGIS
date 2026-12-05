"""
gateway/event_bus.py — Monotonic, bounded, thread-safe SSE Event Bus.

Supports:
  - Monotonically increasing integer event IDs
  - Bounded history buffer (max 500 events)
  - Last-Event-ID replay + explicit gap detection
  - Optional event deduplication keys
  - Async subscriber queues with clean disconnect handling
"""

from __future__ import annotations

import asyncio
import json
import os
import threading
import uuid
from collections import deque
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Deque, Dict, List, Optional, Set, Tuple

MAX_EVENT_HISTORY = 500
DEFAULT_MAX_SSE_SUBSCRIBERS = 64


class SubscriberLimitError(RuntimeError):
    """Raised when the maximum concurrent SSE subscriber limit is reached."""

SUPPORTED_EVENT_CATEGORIES = {
    "system.health",
    "incident.created",
    "incident.updated",
    "evidence.collected",
    "analysis.completed",
    "remediation.proposed",
    "approval.requested",
    "approval.updated",
    "remediation.started",
    "remediation.completed",
    "verification.completed",
    "verification.failed",
    "snapshot.required",
}


@dataclass(frozen=True)
class BusEvent:
    id: int
    event: str
    data: Dict[str, Any]
    timestamp: str

    def to_sse_dict(self) -> Dict[str, str]:
        return {
            "id": str(self.id),
            "event": self.event,
            "data": json.dumps(self.data),
        }


class EventBus:
    """Thread-safe event bus bridging sync orchestrator threads and async SSE streams."""

    def __init__(
        self,
        max_history: int = MAX_EVENT_HISTORY,
        max_subscribers: Optional[int] = None,
    ) -> None:
        self._lock = threading.Lock()
        self._next_id: int = 1
        self._history: Deque[BusEvent] = deque(maxlen=max_history)
        self._seen_dedupe_keys: Deque[str] = deque(maxlen=max_history)
        self._seen_set: Set[str] = set()
        self._subscribers: Dict[str, Tuple[asyncio.AbstractEventLoop, asyncio.Queue[BusEvent]]] = {}
        if max_subscribers is None:
            raw_limit = os.environ.get("AEGIS_MAX_SSE_SUBSCRIBERS", "").strip()
            try:
                max_subscribers = int(raw_limit) if raw_limit else DEFAULT_MAX_SSE_SUBSCRIBERS
            except ValueError:
                max_subscribers = DEFAULT_MAX_SSE_SUBSCRIBERS
        self.max_subscribers = max(1, int(max_subscribers))

    def publish(
        self,
        event_type: str,
        data: Dict[str, Any],
        dedupe_key: Optional[str] = None,
    ) -> Optional[BusEvent]:
        with self._lock:
            if dedupe_key:
                if dedupe_key in self._seen_set:
                    return None
                if len(self._seen_dedupe_keys) == self._seen_dedupe_keys.maxlen:
                    oldest = self._seen_dedupe_keys.popleft()
                    self._seen_set.discard(oldest)
                self._seen_dedupe_keys.append(dedupe_key)
                self._seen_set.add(dedupe_key)

            ev = BusEvent(
                id=self._next_id,
                event=event_type,
                data={**data, "timestamp": data.get("timestamp") or datetime.now(timezone.utc).isoformat()},
                timestamp=datetime.now(timezone.utc).isoformat(),
            )
            self._next_id += 1
            self._history.append(ev)
            subs = list(self._subscribers.values())

        for loop, queue in subs:
            try:
                if not loop.is_closed():
                    loop.call_soon_threadsafe(queue.put_nowait, ev)
            except Exception:
                pass
        return ev

    def replay_since(self, last_event_id: Optional[int]) -> Tuple[List[BusEvent], bool]:
        """
        Returns (events_after_last_id, replay_gap_detected).
        If last_event_id is older than the oldest retained event, replay_gap_detected=True.
        """
        if last_event_id is None:
            return [], False
        with self._lock:
            if not self._history:
                return [], last_event_id > 0 and last_event_id < (self._next_id - 1)
            oldest_id = self._history[0].id
            gap = last_event_id < (oldest_id - 1)
            events = [ev for ev in self._history if ev.id > last_event_id]
            return events, gap

    def subscribe(self) -> Tuple[str, asyncio.Queue[BusEvent]]:
        sub_id = str(uuid.uuid4())
        loop = asyncio.get_running_loop()
        queue: asyncio.Queue[BusEvent] = asyncio.Queue(maxsize=256)
        with self._lock:
            if len(self._subscribers) >= self.max_subscribers:
                raise SubscriberLimitError(
                    f"Maximum concurrent SSE subscribers reached ({self.max_subscribers})."
                )
            self._subscribers[sub_id] = (loop, queue)
        return sub_id, queue

    def subscriber_count(self) -> int:
        with self._lock:
            return len(self._subscribers)

    def unsubscribe(self, sub_id: str) -> None:
        with self._lock:
            self._subscribers.pop(sub_id, None)

    def history_count(self) -> int:
        with self._lock:
            return len(self._history)

