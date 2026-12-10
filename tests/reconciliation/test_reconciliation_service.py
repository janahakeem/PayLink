from datetime import date
from decimal import Decimal

from app.reconciliation.domain.reconciler import PaymentSnapshot
from app.reconciliation.domain.report import (
    DifferenceType,
    ReconciliationReport,
    ResolutionInstruction,
)
from app.reconciliation.domain.service import ReconciliationService
from app.reconciliation.domain.settlement_file import SettlementFileStatus

FILE_DATE = date(2026, 12, 10)
BILLER = "ElectroCo"


class FakePaymentReader:
    def __init__(self, payments: list[PaymentSnapshot]) -> None:
        self._payments = payments
        self.calls: list[tuple[str, date]] = []

    def list_for_reconciliation(
        self, biller: str, file_date: date
    ) -> list[PaymentSnapshot]:
        self.calls.append((biller, file_date))
        return list(self._payments)


class FakeResolver:
    def __init__(self) -> None:
        self.applied: list[ResolutionInstruction] = []

    def resolve(self, instruction: ResolutionInstruction) -> None:
        self.applied.append(instruction)


class FakeReportStore:
    def __init__(self) -> None:
        self._saved: dict[tuple[str, date, str], ReconciliationReport] = {}
        self.save_calls = 0

    def get_by_file_hash(
        self, biller: str, file_date: date, file_hash: str
    ) -> ReconciliationReport | None:
        return self._saved.get((biller, file_date, file_hash))

    def save(
        self,
        biller: str,
        file_date: date,
        file_hash: str,
        report: ReconciliationReport,
    ) -> None:
        self.save_calls += 1
        self._saved[(biller, file_date, file_hash)] = report


def build(payments: list[PaymentSnapshot]):
    reader = FakePaymentReader(payments)
    resolver = FakeResolver()
    store = FakeReportStore()
    service = ReconciliationService(reader, resolver, store)
    return service, reader, resolver, store


def test_valid_file_reconciles_resolves_unknown_and_saves_report():
    csv_text = (
        "PL-1,350.00,2026-12-10\n"
        "PL-2,120.00,2026-12-10\n"
        "TOTAL,2,470.00\n"
    )
    service, reader, resolver, store = build(
        [
            PaymentSnapshot("PL-1", Decimal("350.00"), "COMPLETED"),
            PaymentSnapshot("PL-2", Decimal("120.00"), "UNKNOWN"),
            PaymentSnapshot("PL-3", Decimal("80.00"), "UNKNOWN"),
        ]
    )

    report = service.run(BILLER, FILE_DATE, csv_text)

    assert report.file_status == SettlementFileStatus.VALID
    assert report.differences == ()
    assert reader.calls == [(BILLER, FILE_DATE)]
    assert store.save_calls == 1
    assert {(i.reference, i.target_status) for i in resolver.applied} == {
        ("PL-2", "COMPLETED"),
        ("PL-3", "FAILED"),
    }


def test_bad_file_is_flagged_without_reading_or_resolving_payments():
    bad_csv = "PL-1,350.00,2026-12-10\nTOTAL,1,999.00\n"
    service, reader, resolver, store = build(
        [PaymentSnapshot("PL-1", Decimal("350.00"), "UNKNOWN")]
    )

    report = service.run(BILLER, FILE_DATE, bad_csv)

    assert report.file_status == SettlementFileStatus.FLAGGED
    assert "total amount" in report.flag_reason.lower()
    assert reader.calls == []
    assert resolver.applied == []
    assert store.save_calls == 1


def test_resubmitting_same_file_is_idempotent_with_no_duplicate_resolutions():
    csv_text = "PL-1,350.00,2026-12-10\nTOTAL,1,350.00\n"
    service, reader, resolver, store = build(
        [PaymentSnapshot("PL-1", Decimal("350.00"), "UNKNOWN")]
    )

    first = service.run(BILLER, FILE_DATE, csv_text)
    second = service.run(BILLER, FILE_DATE, csv_text)

    assert second == first
    assert len(resolver.applied) == 1
    assert len(reader.calls) == 1
    assert store.save_calls == 1


def test_failed_payment_in_file_is_reported_and_never_resolved():
    csv_text = "PL-1,350.00,2026-12-10\nTOTAL,1,350.00\n"
    service, _, resolver, _ = build(
        [PaymentSnapshot("PL-1", Decimal("350.00"), "FAILED")]
    )

    report = service.run(BILLER, FILE_DATE, csv_text)

    assert [d.type for d in report.differences] == [DifferenceType.MISMATCH]
    assert resolver.applied == []


def test_different_file_content_for_same_biller_and_date_runs_normally():
    csv_one = "PL-1,350.00,2026-12-10\nTOTAL,1,350.00\n"
    csv_two = "PL-2,100.00,2026-12-10\nTOTAL,1,100.00\n"
    service, reader, _, store = build(
        [
            PaymentSnapshot("PL-1", Decimal("350.00"), "COMPLETED"),
            PaymentSnapshot("PL-2", Decimal("100.00"), "COMPLETED"),
        ]
    )

    service.run(BILLER, FILE_DATE, csv_one)
    service.run(BILLER, FILE_DATE, csv_two)

    assert len(reader.calls) == 2
    assert store.save_calls == 2
