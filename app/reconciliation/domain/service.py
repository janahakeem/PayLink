"""Application-level orchestration for daily settlement reconciliation (US-26)."""

import hashlib
from collections.abc import Sequence
from datetime import date
from typing import Protocol

from app.reconciliation.domain.reconciler import PaymentSnapshot, reconcile
from app.reconciliation.domain.report import ReconciliationReport, ResolutionInstruction
from app.reconciliation.domain.settlement_file import (
    SettlementFileStatus,
    parse_settlement_csv,
)


class PaymentReader(Protocol):
    """Port for loading PayLink payments to compare against a biller file."""

    def list_for_reconciliation(
        self, biller: str, file_date: date
    ) -> Sequence[PaymentSnapshot]: ...


class UnknownPaymentResolver(Protocol):
    """Port for applying resolution instructions to Unknown payments."""

    def resolve(self, instruction: ResolutionInstruction) -> None: ...


class ReconciliationReportStore(Protocol):
    """Port for storing and deduplicating reconciliation reports by file hash."""

    def get_by_file_hash(
        self, biller: str, file_date: date, file_hash: str
    ) -> ReconciliationReport | None: ...

    def save(
        self,
        biller: str,
        file_date: date,
        file_hash: str,
        report: ReconciliationReport,
    ) -> None: ...


class ReconciliationService:
    """Runs idempotent settlement reconciliation without mutating Failed records."""

    def __init__(
        self,
        payments: PaymentReader,
        resolver: UnknownPaymentResolver,
        reports: ReconciliationReportStore,
    ) -> None:
        self._payments = payments
        self._resolver = resolver
        self._reports = reports

    def run(self, biller: str, file_date: date, csv_text: str) -> ReconciliationReport:
        file_hash = hashlib.sha256(csv_text.encode("utf-8")).hexdigest()
        existing = self._reports.get_by_file_hash(biller, file_date, file_hash)
        if existing is not None:
            return existing

        settlement = parse_settlement_csv(csv_text, file_date)
        if settlement.status != SettlementFileStatus.VALID:
            report = ReconciliationReport(settlement.status, settlement.flag_reason)
            self._reports.save(biller, file_date, file_hash, report)
            return report

        payments = self._payments.list_for_reconciliation(biller, file_date)
        report = reconcile(settlement, payments)
        for instruction in report.instructions:
            self._resolver.resolve(instruction)
        self._reports.save(biller, file_date, file_hash, report)
        return report
