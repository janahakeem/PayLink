from dataclasses import replace
from datetime import date
from decimal import Decimal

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


def test_unknown_payment_listed_by_biller_is_to_be_completed():
    report = reconcile(
        valid_file(("PL-1", "350.00")), [payment("PL-1", "350.00", "UNKNOWN")]
    )
    assert len(report.instructions) == 1
    instruction = report.instructions[0]
    assert instruction.reference == "PL-1"
    assert instruction.target_status == "COMPLETED"
    assert instruction.reason_code == "SETTLEMENT_CONFIRMED"


def test_unknown_payment_not_listed_in_valid_file_is_to_be_failed():
    report = reconcile(valid_file(), [payment("PL-1", "350.00", "UNKNOWN")])
    assert len(report.instructions) == 1
    instruction = report.instructions[0]
    assert instruction.reference == "PL-1"
    assert instruction.target_status == "FAILED"  # never REFUNDED directly
    assert instruction.reason_code == "SETTLEMENT_NOT_FOUND"
    assert report.differences == ()


def test_unknown_payment_with_different_amount_is_flagged_not_completed():
    report = reconcile(
        valid_file(("PL-1", "340.00")), [payment("PL-1", "350.00", "UNKNOWN")]
    )
    assert report.instructions == ()
    assert [d.type for d in report.differences] == [DifferenceType.MISMATCH]


def test_flagged_file_leaves_unknown_payments_untouched():
    flagged = SettlementFile(
        FILE_DATE, SettlementFileStatus.FLAGGED, (), "Total amount mismatch"
    )
    report = reconcile(flagged, [payment("PL-1", "350.00", "UNKNOWN")])
    assert report.instructions == ()


def test_only_unknown_payments_get_instructions():
    report = reconcile(
        valid_file(("PL-1", "350.00"), ("PL-2", "120.00")),
        [
            payment("PL-1", "350.00", "COMPLETED"),
            payment("PL-2", "120.00", "UNKNOWN"),
            payment("PL-3", "80.00", "FAILED"),
        ],
    )
    assert [i.reference for i in report.instructions] == ["PL-2"]


def test_mixed_unknown_payments_are_resolved_independently():
    report = reconcile(
        valid_file(("PL-1", "350.00")),
        [
            payment("PL-1", "350.00", "UNKNOWN"),
            payment("PL-2", "120.00", "UNKNOWN"),
        ],
    )
    outcome = {i.reference: i.target_status for i in report.instructions}
    assert outcome == {"PL-1": "COMPLETED", "PL-2": "FAILED"}


def test_running_the_same_file_again_gives_no_new_instructions():
    settlement = valid_file(("PL-1", "350.00"))
    first = reconcile(settlement, [payment("PL-1", "350.00", "UNKNOWN")])
    assert len(first.instructions) == 1

    # the payment module applied the instruction, so the payment is no longer Unknown
    applied = replace(
        payment("PL-1", "350.00", "UNKNOWN"),
        status=first.instructions[0].target_status,
    )
    second = reconcile(settlement, [applied])
    assert second.instructions == ()
    assert second.differences == ()


def test_duplicate_line_in_file_gives_one_instruction_per_payment():
    report = reconcile(
        valid_file(("PL-1", "350.00"), ("PL-1", "350.00")),
        [payment("PL-1", "350.00", "UNKNOWN")],
    )
    assert len(report.instructions) == 1
