"""Pay-a-bill flow (brief 2.2, FR-8, FR-9, FR-16).

The fee comes from the fees module through FeeQuoter. The money path is PaymentService.
The customer is notified only for outcomes that have a template: COMPLETED and FAILED.
"""

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from uuid import UUID

from app.common.domain.clock import require_aware
from app.payments.domain.idempotency import PaymentService
from app.payments.domain.lifecycle import PaymentStatus
from app.payments.domain.ports import (
    FeeQuoter,
    FinalOutcome,
    PaymentNotifier,
    PaymentRequest,
    PaymentResult,
)


@dataclass(frozen=True)
class PayBillCommand:
    customer_id: UUID
    wallet_id: UUID
    biller: str
    bill_reference: str
    amount: Decimal
    idempotency_key: str
    paid_at: datetime


class PayBillService:
    def __init__(
        self, payments: PaymentService, fees: FeeQuoter, notifier: PaymentNotifier
    ) -> None:
        self._payments = payments
        self._fees = fees
        self._notifier = notifier

    def pay(self, cmd: PayBillCommand) -> PaymentResult:
        require_aware(cmd.paid_at)
        fee = self._fees.calculate_fee(cmd.biller, cmd.amount, cmd.paid_at)
        result = self._payments.submit(
            PaymentRequest(
                wallet_id=cmd.wallet_id,
                bill_reference=cmd.bill_reference,
                amount=cmd.amount,
                fee=fee,
                idempotency_key=cmd.idempotency_key,
            )
        )
        if not result.replayed:
            self._announce(cmd, result)
        return result

    def _announce(self, cmd: PayBillCommand, result: PaymentResult) -> None:
        if result.status is PaymentStatus.COMPLETED:
            self._notifier.payment_finished(
                cmd.customer_id,
                result.payment_id,
                FinalOutcome.COMPLETED,
                cmd.amount,
                "",
            )
        elif result.status is PaymentStatus.REFUNDED:
            self._notifier.payment_finished(
                cmd.customer_id,
                result.payment_id,
                FinalOutcome.FAILED,
                cmd.amount,
                "the biller did not accept the payment",
            )
