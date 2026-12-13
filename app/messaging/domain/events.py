"""Pure domain event primitives and in-memory event bus for async modules."""

from __future__ import annotations

import json
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Protocol
from uuid import uuid4

from app.common.domain.clock import CAIRO_TZ, require_aware

PAYMENT_FINISHED_EVENT = "payment.finished"
RECONCILIATION_REQUESTED_EVENT = "reconciliation.requested"
RECONCILIATION_COMPLETED_EVENT = "reconciliation.completed"


@dataclass(frozen=True)
class DomainEvent:
    """Serializable event envelope passed across module boundaries via a broker."""

    event_id: str
    event_type: str
    payload: dict[str, Any]
    occurred_at: datetime

    def __post_init__(self) -> None:
        if not self.event_id:
            raise ValueError("event_id must be non-empty")
        if not self.event_type:
            raise ValueError("event_type must be non-empty")
        require_aware(self.occurred_at)

    @classmethod
    def create(
        cls,
        event_type: str,
        payload: dict[str, Any],
        occurred_at: datetime | None = None,
        event_id: str | None = None,
    ) -> DomainEvent:
        return cls(
            event_id=event_id or str(uuid4()),
            event_type=event_type,
            payload=payload,
            occurred_at=occurred_at or datetime.now(CAIRO_TZ),
        )

    def to_json(self) -> str:
        return json.dumps(
            {
                "event_id": self.event_id,
                "event_type": self.event_type,
                "payload": self.payload,
                "occurred_at": self.occurred_at.isoformat(),
            },
            sort_keys=True,
        )

    @classmethod
    def from_json(cls, raw: str | bytes) -> DomainEvent:
        text = raw.decode("utf-8") if isinstance(raw, bytes) else raw
        data = json.loads(text)
        return cls(
            event_id=str(data["event_id"]),
            event_type=str(data["event_type"]),
            payload=dict(data["payload"]),
            occurred_at=datetime.fromisoformat(data["occurred_at"]),
        )


EventHandler = Callable[[DomainEvent], None]


class EventPublisher(Protocol):
    """Port for publishing domain events to a message broker."""

    def publish(self, event: DomainEvent) -> None: ...


class InMemoryEventBus:
    """In-memory pub/sub broker for unit and component tests.

    Set auto_dispatch=False to buffer published events until drain() is called,
    simulating asynchronous queue delivery.
    """

    def __init__(self, auto_dispatch: bool = True) -> None:
        self._auto_dispatch = auto_dispatch
        self._handlers: dict[str, list[EventHandler]] = defaultdict(list)
        self.published: list[DomainEvent] = []
        self.pending: list[DomainEvent] = []

    def subscribe(self, event_type: str, handler: EventHandler) -> None:
        self._handlers[event_type].append(handler)

    def publish(self, event: DomainEvent) -> None:
        self.published.append(event)
        if self._auto_dispatch:
            self._dispatch(event)
        else:
            self.pending.append(event)

    def drain(self) -> int:
        processed = 0
        while self.pending:
            event = self.pending.pop(0)
            self._dispatch(event)
            processed += 1
        return processed

    def _dispatch(self, event: DomainEvent) -> None:
        for handler in (*self._handlers[event.event_type], *self._handlers["*"]):
            handler(event)
