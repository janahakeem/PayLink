"""Customer refund request for a Completed payment (FR-27, US-27).

Pure rules. Money moves only when support approves, through the wallet's credit().
The payment status never changes: it stays COMPLETED (US-27 N2).
"""

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from enum import Enum
from typing import Callable, Protocol
from uuid import UUID, uuid4

from app.payments.domain.lifecycle import PaymentStatus

APPROVER_ROLE = "SUPPORT"


class RefundStatus(str, Enum):
    PENDING = "PENDING"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"


class RefundNotAllowed(Exception):
    """The payment is not eligible, or the request was already decided."""


class NotAuthorised(Exception):
    """Only support employees can approve or reject refunds (US-27 E6)."""


@dataclass(frozen=True)
class PaymentSnapshot:
    payment_id: UUID
    wallet_id: UUID
    status: PaymentStatus
    amount: Decimal  # bill amount, excluding the service fee (US-27 N1)


@dataclass
class RefundRequest:
    refund_id: UUID
    payment_id: UUID
    reason: str
    status: RefundStatus
    requested_at: datetime
    decided_at: datetime | None = None
    decision_reason_code: str | None = None
    decided_by: UUID | None = None


class RefundStore(Protocol):
    def get_payment(self, payment_id: UUID) -> PaymentSnapshot: ...

    def find_for_payment(self, payment_id: UUID) -> RefundRequest | None: ...

    def get(self, refund_id: UUID) -> RefundRequest: ...

    def save(self, refund: RefundRequest) -> None: ...


class RefundWallet(Protocol):
    def credit(
        self, wallet_id: UUID, amount: Decimal, reason: str, reference: str
    ) -> None: ...


class RefundService:
    def __init__(
        self, store: RefundStore, wallet: RefundWallet, clock: Callable[[], datetime]
    ) -> None:
        self._store = store
        self._wallet = wallet
        self._clock = clock

    def request(self, payment_id: UUID, reason: str) -> RefundRequest:
        payment = self._store.get_payment(payment_id)
        if payment.status is not PaymentStatus.COMPLETED:
            raise RefundNotAllowed("only a Completed payment can be refunded")
        if self._store.find_for_payment(payment_id) is not None:
            raise RefundNotAllowed("this payment already has a refund request")
        refund = RefundRequest(
            uuid4(), payment_id, reason, RefundStatus.PENDING, self._clock()
        )
        self._store.save(refund)
        return refund

    def decide(
        self,
        refund_id: UUID,
        approver_id: UUID,
        approver_role: str,
        approve: bool,
        reason_code: str,
    ) -> RefundRequest:
        if approver_role != APPROVER_ROLE:
            raise NotAuthorised("only support employees can decide refunds")
        refund = self._store.get(refund_id)
        if refund.status is not RefundStatus.PENDING:
            raise RefundNotAllowed("this refund request was already decided")
        if approve:
            payment = self._store.get_payment(refund.payment_id)
            self._wallet.credit(
                payment.wallet_id,
                payment.amount,
                "REFUND",
                f"REFUND-{refund.payment_id}",
            )
            refund.status = RefundStatus.APPROVED
        else:
            refund.status = RefundStatus.REJECTED
        refund.decided_at = self._clock()
        refund.decision_reason_code = reason_code
        refund.decided_by = approver_id
        self._store.save(refund)
        return refund
