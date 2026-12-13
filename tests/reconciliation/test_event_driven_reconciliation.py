from datetime import date, datetime
from decimal import Decimal

import pytest

from app.common.domain.clock import CAIRO_TZ
from app.messaging.domain.events import (
    RECONCILIATION_COMPLETED_EVENT,
    RECONCILIATION_REQUESTED_EVENT,
    DomainEvent,
    InMemoryEventBus,
)
from app.reconciliation.domain.events import (
    ReconciliationEventHandler,
    ReconciliationEventPublisher,
)
from app.reconciliation.domain.reconciler import PaymentSnapshot
from app.reconciliation.domain.report import DifferenceType
from app.reconciliation.domain.service import ReconciliationService
from app.reconciliation.domain.settlement_file import SettlementFileStatus

NOW = datetime(2026, 12, 11, 2, 0, tzinfo=CAIRO_TZ)


class InMemoryPaymentReader:
    def __init__(self, rows: list[PaymentSnapshot]) -> None:
        self._rows = rows

    def list_for_reconciliation(self, biller: str, file_date: date):
        return list(self._rows)


class RecordingResolver:
    def __init__(self) -> None:
        self.resolved = []

    def resolve(self, instruction) -> None:
        self.resolved.append(instruction)


class InMemoryReportStore:
    def __init__(self) -> None:
        self._reports = {}

    def get_by_file_hash(self, biller: str, file_date: date, file_hash: str):
        return self._reports.get((biller, file_date, file_hash))

    def save(self, biller: str, file_date: date, file_hash: str, report) -> None:
        self._reports[(biller, file_date, file_hash)] = report


def test_reconciliation_runs_asynchronously_via_event_bus():
    bus = InMemoryEventBus(auto_dispatch=False)
    completed_events = []
    resolver = RecordingResolver()
    reports = InMemoryReportStore()

    service = ReconciliationService(
        payments=InMemoryPaymentReader(
            [
                PaymentSnapshot("PL-1001", Decimal("350.00"), "FAILED"),
                PaymentSnapshot("PL-1002", Decimal("120.00"), "UNKNOWN"),
            ]
        ),
        resolver=resolver,
        reports=reports,
    )
    handler = ReconciliationEventHandler(service, publisher=bus, clock=lambda: NOW)
    bus.subscribe(RECONCILIATION_REQUESTED_EVENT, handler)
    bus.subscribe(RECONCILIATION_COMPLETED_EVENT, completed_events.append)

    publisher = ReconciliationEventPublisher(bus, clock=lambda: NOW)
    csv_text = (
        "PL-1001,350.00,2026-12-10\n"
        "PL-1002,120.00,2026-12-10\n"
        "TOTAL,2,470.00\n"
    )
    publisher.request_reconciliation("ElectroCo", date(2026, 12, 10), csv_text)

    # Queued only; reconciliation worker has not run yet
    assert len(bus.pending) == 1
    assert resolver.resolved == []
    assert completed_events == []

    # Drain executes reconciliation.requested, then reconciliation.completed
    drained = bus.drain()
    assert drained == 2
    assert len(resolver.resolved) == 1
    assert resolver.resolved[0].reference == "PL-1002"
    assert resolver.resolved[0].target_status == "COMPLETED"

    assert len(completed_events) == 1
    summary = completed_events[0].payload
    assert summary["biller"] == "ElectroCo"
    assert summary["file_status"] == SettlementFileStatus.VALID.value
    assert summary["differences_count"] == 1
    assert summary["resolutions_count"] == 1

    # Verify stored report has the MISMATCH difference for FAILED payment PL-1001
    stored = next(iter(reports._reports.values()))
    assert stored.differences[0].type is DifferenceType.MISMATCH


def test_reconciliation_handler_rejects_unexpected_event_type():
    service = ReconciliationService(
        payments=InMemoryPaymentReader([]),
        resolver=RecordingResolver(),
        reports=InMemoryReportStore(),
    )
    handler = ReconciliationEventHandler(service)
    wrong = DomainEvent.create("payment.finished", {})

    with pytest.raises(ValueError, match="Unsupported reconciliation event"):
        handler(wrong)
