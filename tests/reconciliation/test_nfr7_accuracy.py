"""NFR-7 (docs/requirements.md): compare 1,000 settlement lines against PayLink's
records with 10 planted differences, and verify the report lists exactly those
10 and no others."""

from datetime import date
from decimal import Decimal

from app.reconciliation.domain.reconciler import PaymentSnapshot, reconcile
from app.reconciliation.domain.report import DifferenceType
from app.reconciliation.domain.settlement_file import (
    SettlementFileStatus,
    parse_settlement_csv,
)

FILE_DATE = date(2026, 12, 10)


def test_nfr7_thousand_payments_with_ten_planted_differences():
    wrong_amount_refs = {"PL-0010", "PL-0020", "PL-0030"}
    failed_in_paylink_refs = {"PL-0100", "PL-0200", "PL-0300"}
    missing_from_paylink_refs = {"PL-0400", "PL-0500"}
    missing_from_file_refs = ("PL-1001", "PL-1002")

    csv_rows: list[str] = []
    csv_total = Decimal("0.00")
    payments: list[PaymentSnapshot] = []

    for i in range(1, 1001):
        ref = f"PL-{i:04d}"
        paylink_amount = Decimal("50.00") + Decimal(i)
        biller_amount = (
            paylink_amount - Decimal("10.00")
            if ref in wrong_amount_refs
            else paylink_amount
        )
        csv_rows.append(f"{ref},{biller_amount:.2f},{FILE_DATE.isoformat()}")
        csv_total += biller_amount

        if ref in missing_from_paylink_refs:
            continue
        status = "FAILED" if ref in failed_in_paylink_refs else "COMPLETED"
        payments.append(PaymentSnapshot(ref, paylink_amount, status))

    for idx, ref in enumerate(missing_from_file_refs, start=1001):
        payments.append(
            PaymentSnapshot(ref, Decimal("50.00") + Decimal(idx), "COMPLETED")
        )

    csv_rows.append(f"TOTAL,1000,{csv_total:.2f}")
    settlement = parse_settlement_csv("\n".join(csv_rows) + "\n", FILE_DATE)

    assert settlement.status == SettlementFileStatus.VALID
    assert len(settlement.lines) == 1000

    report = reconcile(settlement, payments)

    expected = {
        *((DifferenceType.MISMATCH, ref) for ref in wrong_amount_refs),
        *((DifferenceType.MISMATCH, ref) for ref in failed_in_paylink_refs),
        *(
            (DifferenceType.UNMATCHED_BILLER_RECORD, ref)
            for ref in missing_from_paylink_refs
        ),
        *(
            (DifferenceType.MISSING_FROM_SETTLEMENT, ref)
            for ref in missing_from_file_refs
        ),
    }

    assert report.file_status == SettlementFileStatus.VALID
    assert len(report.differences) == 10
    assert {(d.type, d.reference) for d in report.differences} == expected
    assert report.instructions == ()
