"""Domain event publisher and consumer for asynchronous reconciliation."""

from __future__ import annotations

from collections.abc import Callable
from datetime import date, datetime

from app.common.domain.clock import CAIRO_TZ
from app.messaging.domain.events import (
    RECONCILIATION_COMPLETED_EVENT,
    RECONCILIATION_REQUESTED_EVENT,
    DomainEvent,
    EventPublisher,
)
from app.reconciliation.domain.report import ReconciliationReport
from app.reconciliation.domain.service import ReconciliationService


class ReconciliationEventPublisher:
    """Enqueues nightly settlement reconciliation jobs onto the event bus."""

    def __init__(
        self,
        publisher: EventPublisher,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._publisher = publisher
        self._clock = clock or (lambda: datetime.now(CAIRO_TZ))

    def request_reconciliation(
        self, biller: str, file_date: date, csv_text: str
    ) -> DomainEvent:
        event = DomainEvent.create(
            event_type=RECONCILIATION_REQUESTED_EVENT,
            payload={
                "biller": biller,
                "file_date": file_date.isoformat(),
                "csv_text": csv_text,
            },
            occurred_at=self._clock(),
        )
        self._publisher.publish(event)
        return event


class ReconciliationEventHandler:
    """Consumes reconciliation.requested events and emits reconciliation.completed."""

    def __init__(
        self,
        service: ReconciliationService,
        publisher: EventPublisher | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._service = service
        self._publisher = publisher
        self._clock = clock or (lambda: datetime.now(CAIRO_TZ))

    def __call__(self, event: DomainEvent) -> ReconciliationReport:
        if event.event_type != RECONCILIATION_REQUESTED_EVENT:
            raise ValueError(f"Unsupported reconciliation event: {event.event_type}")

        payload = event.payload
        biller = str(payload["biller"])
        file_date = date.fromisoformat(str(payload["file_date"]))
        csv_text = str(payload["csv_text"])

        report = self._service.run(biller, file_date, csv_text)
        if self._publisher is not None:
            completed = DomainEvent.create(
                event_type=RECONCILIATION_COMPLETED_EVENT,
                payload={
                    "biller": biller,
                    "file_date": file_date.isoformat(),
                    "file_status": report.file_status.value,
                    "flag_reason": report.flag_reason,
                    "differences_count": len(report.differences),
                    "resolutions_count": len(report.instructions),
                },
                occurred_at=self._clock(),
            )
            self._publisher.publish(completed)
        return report
