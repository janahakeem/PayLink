from datetime import date
from decimal import Decimal

import pytest

from app.reconciliation.domain.reconciler import PaymentSnapshot, reconcile
from app.reconciliation.domain.report import DifferenceType
from app.reconciliation.domain.settlement_file import (
    SettlementFile,
    SettlementFileStatus,
    SettlementLine,
)

FILE_DATE = date(2026, 12, 10)


def valid_file(*lines):
    return SettlementFile(
        FILE_DATE,
        SettlementFileStatus.VALID,
        tuple(SettlementLine(ref, Decimal(amount)) for ref, amount in lines),
    )


def payment(reference, amount, status):
    return PaymentSnapshot(reference, Decimal(amount), status)


def test_matching_completed_payment_has_no_difference():
    report = reconcile(
        valid_file(("PL-1", "350.00")), [payment("PL-1", "350.00", "COMPLETED")]
    )
    assert report.file_status == SettlementFileStatus.VALID
    assert report.differences == ()


def test_amount_mismatch_is_flagged():
    report = reconcile(
        valid_file(("PL-1", "340.00")), [payment("PL-1", "350.00", "COMPLETED")]
    )
    assert len(report.differences) == 1
    difference = report.differences[0]
    assert difference.type == DifferenceType.MISMATCH
    assert difference.reference == "PL-1"
    assert "amount" in difference.description.lower()


def test_biller_record_unknown_to_paylink_is_unmatched():
    report = reconcile(valid_file(("PL-9", "50.00")), [])
    assert len(report.differences) == 1
    assert report.differences[0].type == DifferenceType.UNMATCHED_BILLER_RECORD
    assert report.differences[0].reference == "PL-9"


def test_completed_payment_missing_from_file_is_flagged():
    report = reconcile(valid_file(), [payment("PL-1", "350.00", "COMPLETED")])
    assert len(report.differences) == 1
    assert report.differences[0].type == DifferenceType.MISSING_FROM_SETTLEMENT
    assert report.differences[0].reference == "PL-1"


def test_failed_payment_not_in_file_is_consistent():
    report = reconcile(valid_file(), [payment("PL-1", "350.00", "FAILED")])
    assert report.differences == ()


def test_unknown_payment_with_matching_line_is_not_a_difference():
    report = reconcile(
        valid_file(("PL-1", "350.00")), [payment("PL-1", "350.00", "UNKNOWN")]
    )
    assert report.differences == ()


def test_unknown_payment_with_different_amount_is_flagged():
    report = reconcile(
        valid_file(("PL-1", "340.00")), [payment("PL-1", "350.00", "UNKNOWN")]
    )
    assert [d.type for d in report.differences] == [DifferenceType.MISMATCH]


@pytest.mark.parametrize("status", ["FAILED", "REFUNDED", "REJECTED"])
def test_payment_that_biller_received_but_paylink_did_not_complete(status):
    report = reconcile(
        valid_file(("PL-1", "350.00")), [payment("PL-1", "350.00", status)]
    )
    assert [d.type for d in report.differences] == [DifferenceType.MISMATCH]
    assert status in report.differences[0].description


def test_flagged_file_is_not_compared():
    flagged = SettlementFile(
        FILE_DATE, SettlementFileStatus.FLAGGED, (), "Count mismatch with total row"
    )
    report = reconcile(flagged, [payment("PL-1", "350.00", "COMPLETED")])
    assert report.file_status == SettlementFileStatus.FLAGGED
    assert report.flag_reason == "Count mismatch with total row"
    assert report.differences == ()
