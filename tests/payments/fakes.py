"""Test doubles. They record calls so tests can count holds, captures and notifications.
They are not the real wallet."""

from datetime import datetime
from decimal import Decimal
from threading import Lock
from uuid import UUID

from app.common.errors import HoldNotFound, InsufficientFunds
from app.payments.domain.lifecycle import PaymentStatus
from app.payments.domain.ports import (
    BillerOutcome,
    FinalOutcome,
    PaymentRecord,
    PaymentRequest,
    UnknownItem,
)
from app.payments.domain.refund import PaymentSnapshot, RefundRequest


class FakeWallet:
    def __init__(self, available: Decimal = Decimal("10000.00")) -> None:
        self.available = available
        self.held: dict[str, Decimal] = {}
        self.hold_calls: list[tuple[UUID, Decimal, str]] = []
        self.released: list[str] = []
        self.captured: dict[str, tuple[Decimal, Decimal]] = {}
        self.credits: list[tuple[UUID, Decimal, str, str]] = []
        self._lock = Lock()

    def hold(self, wallet_id: UUID, amount: Decimal, payment_ref: str) -> None:
        with self._lock:
            if payment_ref in self.held:
                return
            if amount > self.available:
                raise InsufficientFunds(f"need {amount}, have {self.available}")
            self.available -= amount
            self.held[payment_ref] = amount
            self.hold_calls.append((wallet_id, amount, payment_ref))

    def release_hold(self, payment_ref: str) -> None:
        with self._lock:
            if payment_ref not in self.held:
                raise HoldNotFound(payment_ref)
            self.available += self.held.pop(payment_ref)
            self.released.append(payment_ref)

    def capture(
        self, payment_ref: str, biller_amount: Decimal, fee_amount: Decimal
    ) -> None:
        with self._lock:
            if payment_ref not in self.held:
                raise HoldNotFound(payment_ref)
            if biller_amount + fee_amount != self.held[payment_ref]:
                raise ValueError(
                    "biller_amount + fee_amount must equal the held amount"
                )
            del self.held[payment_ref]
            self.captured[payment_ref] = (biller_amount, fee_amount)

    def credit(
        self, wallet_id: UUID, amount: Decimal, reason: str, reference: str
    ) -> None:
        with self._lock:
            if any(
                w == wallet_id and r == reason and ref == reference
                for w, _, r, ref in self.credits
            ):
                return
            self.available += amount
            self.credits.append((wallet_id, amount, reason, reference))


class FakeBiller:
    def __init__(self, outcome: BillerOutcome = BillerOutcome.CONFIRMED) -> None:
        self.outcome = outcome
        self.calls: list[tuple[str, str, Decimal]] = []
        self.query_answers: list[BillerOutcome] = []
        self.query_calls: list[str] = []
        self._lock = Lock()

    def send(
        self, payment_ref: str, bill_reference: str, amount: Decimal
    ) -> BillerOutcome:
        with self._lock:
            self.calls.append((payment_ref, bill_reference, amount))
        return self.outcome

    def query(self, payment_ref: str) -> BillerOutcome:
        with self._lock:
            self.query_calls.append(payment_ref)
            return self.query_answers.pop(0)


class FakeFeeQuoter:
    def __init__(self, fee: Decimal = Decimal("2.50")) -> None:
        self.fee = fee
        self.calls: list[tuple[str, Decimal, datetime]] = []

    def calculate_fee(self, biller: str, amount: Decimal, paid_at: datetime) -> Decimal:
        self.calls.append((biller, amount, paid_at))
        return self.fee


class FakeNotifier:
    def __init__(self) -> None:
        self.sent: list[tuple[UUID, UUID, FinalOutcome, Decimal, str]] = []

    def payment_finished(
        self, customer_id, payment_id, outcome, amount, reason
    ) -> None:
        self.sent.append((customer_id, payment_id, outcome, amount, reason))


class FakeIdempotencyStore:
    """One record per (wallet, key). The lock stands in for the database UNIQUE constraint."""

    def __init__(self) -> None:
        self._by_key: dict[tuple[UUID, str], PaymentRecord] = {}
        self._by_id: dict[UUID, PaymentRecord] = {}
        self._unknown_since: dict[UUID, datetime] = {}
        self._retries: dict[UUID, int] = {}
        self._agents: dict[UUID, UUID | None] = {}
        self._lock = Lock()

    def get_or_reserve(
        self, request: PaymentRequest, payment_id: UUID
    ) -> tuple[bool, PaymentRecord]:
        key = (request.wallet_id, request.idempotency_key)
        with self._lock:
            if key in self._by_key:
                return False, self._by_key[key]
            record = PaymentRecord(
                payment_id,
                request.fingerprint(),
                PaymentStatus.INITIATED,
                service_id=request.service_id,
            )
            self._by_key[key] = record
            self._by_id[payment_id] = record
            self._agents[payment_id] = request.agent_id
            return True, record

    def save_status(self, payment_id: UUID, status: PaymentStatus) -> None:
        with self._lock:
            self._by_id[payment_id].status = status

    def mark_unknown(self, payment_id: UUID, at: datetime) -> None:
        with self._lock:
            self._by_id[payment_id].status = PaymentStatus.UNKNOWN
            self._unknown_since[payment_id] = at
            self._retries[payment_id] = 0

    def list_unknown(self) -> list[UnknownItem]:
        with self._lock:
            items = []
            for payment_id, record in self._by_id.items():
                if record.status is PaymentStatus.UNKNOWN:
                    wallet_id, _, amount, fee = record.fingerprint
                    items.append(
                        UnknownItem(
                            payment_id=payment_id,
                            payment_ref=f"PAY-{payment_id}",
                            wallet_id=wallet_id,
                            amount=amount,
                            fee=fee,
                            unknown_since=self._unknown_since[payment_id],
                            retry_count=self._retries[payment_id],
                            agent_id=self._agents.get(payment_id),
                        )
                    )
            return items

    def save_retry(self, payment_id: UUID, retry_count: int) -> None:
        with self._lock:
            self._retries[payment_id] = retry_count

    def current_status(self, payment_id: UUID) -> PaymentStatus:
        with self._lock:
            return self._by_id[payment_id].status


class FakeRefundStore:
    def __init__(self, payments: dict[UUID, PaymentSnapshot]) -> None:
        self._payments = payments
        self._refunds: dict[UUID, RefundRequest] = {}

    def get_payment(self, payment_id: UUID) -> PaymentSnapshot:
        return self._payments[payment_id]

    def find_for_payment(self, payment_id: UUID) -> RefundRequest | None:
        return next(
            (r for r in self._refunds.values() if r.payment_id == payment_id), None
        )

    def get(self, refund_id: UUID) -> RefundRequest:
        return self._refunds[refund_id]

    def save(self, refund: RefundRequest) -> None:
        self._refunds[refund.refund_id] = refund
