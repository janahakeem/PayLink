"""Hard Case #7 (brief section 2.7): the nightly settlement file lists a payment
PayLink has as Failed. The difference is flagged in the reconciliation report for
support to review (the payment is not changed)."""

from datetime import date
from decimal import Decimal

from app.reconciliation.domain.reconciler import PaymentSnapshot, reconcile
from app.reconciliation.domain.report import DifferenceType
from app.reconciliation.domain.settlement_file import (
    SettlementFileStatus,
    parse_settlement_csv,
)


def test_failed_payment_listed_by_biller_is_flagged_not_changed():
    settlement = parse_settlement_csv(
        "PL-1001,350.00,2026-12-10\nTOTAL,1,350.00\n", date(2026, 12, 10)
    )
    failed = PaymentSnapshot("PL-1001", Decimal("350.00"), "FAILED")

    report = reconcile(settlement, [failed])

    assert report.file_status == SettlementFileStatus.VALID
    assert len(report.differences) == 1
    difference = report.differences[0]
    assert difference.type == DifferenceType.MISMATCH
    assert difference.reference == "PL-1001"
    assert "FAILED" in difference.description
    assert failed.status == "FAILED"  # the record is untouched
