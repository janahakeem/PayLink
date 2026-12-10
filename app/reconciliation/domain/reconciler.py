from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal

from app.reconciliation.domain.report import (
    DifferenceType,
    ReconciliationDifference,
    ReconciliationReport,
)
from app.reconciliation.domain.settlement_file import (
    SettlementFile,
    SettlementFileStatus,
)

COMPLETED = "COMPLETED"
UNKNOWN = "UNKNOWN"


@dataclass(frozen=True)
class PaymentSnapshot:
    """What reconciliation needs to know about a PayLink payment. The payment
    module maps its own record to this, so we do not depend on its ORM."""

    reference: str
    amount: Decimal  # the bill amount sent to the biller, without PayLink's fee
    status: str


def reconcile(
    settlement: SettlementFile, payments: Sequence[PaymentSnapshot]
) -> ReconciliationReport:
    """Compare a settlement file with PayLink's payments and list differences.
    Never changes a payment: it only reports (Hard Case #7)."""
    if settlement.status != SettlementFileStatus.VALID:
        return ReconciliationReport(settlement.status, settlement.flag_reason)

    by_reference = {payment.reference: payment for payment in payments}
    listed: set[str] = set()
    differences: list[ReconciliationDifference] = []

    for line in settlement.lines:
        listed.add(line.reference)
        payment = by_reference.get(line.reference)
        if payment is None:
            differences.append(
                ReconciliationDifference(
                    DifferenceType.UNMATCHED_BILLER_RECORD,
                    line.reference,
                    f"Biller listed {line.amount} but PayLink has no such payment",
                )
            )
        elif payment.status not in (COMPLETED, UNKNOWN):
            differences.append(
                ReconciliationDifference(
                    DifferenceType.MISMATCH,
                    line.reference,
                    f"PayLink has {payment.status} but the biller received "
                    f"{line.amount}",
                )
            )
        elif payment.amount != line.amount:
            differences.append(
                ReconciliationDifference(
                    DifferenceType.MISMATCH,
                    line.reference,
                    f"Amount differs: PayLink {payment.amount}, "
                    f"biller {line.amount}",
                )
            )

    for payment in payments:
        if payment.reference not in listed and payment.status == COMPLETED:
            differences.append(
                ReconciliationDifference(
                    DifferenceType.MISSING_FROM_SETTLEMENT,
                    payment.reference,
                    "PayLink completed this payment but the biller did not list it",
                )
            )

    return ReconciliationReport(
        SettlementFileStatus.VALID, None, tuple(differences)
    )