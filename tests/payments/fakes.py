"""Test doubles. They record calls so tests can count holds and biller calls."""

from decimal import Decimal
from threading import Lock
from uuid import UUID

from app.payments.domain.lifecycle import PaymentStatus
from app.payments.domain.ports import (
    BillerOutcome,
    HoldNotFound,
    InsufficientFunds,
    PaymentRecord,
    PaymentRequest,
)


class FakeWallet:
    def __init__(self, available: Decimal = Decimal("10000.00")) -> None:
        self.available = available
        self.held: dict[str, Decimal] = {}
        self.hold_calls: list[tuple[str, Decimal, str]] = []
        self.released: list[str] = []
        self.captured: dict[str, tuple[Decimal, Decimal]] = {}
        self._lock = Lock()

    def hold(self, wallet_id: str, amount: Decimal, payment_ref: str) -> None:
        with self._lock:
            if payment_ref in self.held:  # same hold twice does nothing 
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

    def capture(self, payment_ref: str, biller_amount: Decimal, fee_amount: Decimal) -> None:
        with self._lock:
            if payment_ref not in self.held:
                raise HoldNotFound(payment_ref)
            if biller_amount + fee_amount != self.held[payment_ref]:
                raise ValueError("biller_amount + fee_amount must equal the held amount")
            del self.held[payment_ref]
            self.captured[payment_ref] = (biller_amount, fee_amount)


class FakeBiller:
    def __init__(self, outcome: BillerOutcome = BillerOutcome.CONFIRMED) -> None:
        self.outcome = outcome
        self.calls: list[tuple[str, str, Decimal]] = []
        self._lock = Lock()

    def send(self, payment_ref: str, bill_reference: str, amount: Decimal) -> BillerOutcome:
        with self._lock:
            self.calls.append((payment_ref, bill_reference, amount))
        return self.outcome


class FakeIdempotencyStore:
    """One record per (wallet, key). The lock stands in for the database UNIQUE constraint."""

    def __init__(self) -> None:
        self._by_key: dict[tuple[str, str], PaymentRecord] = {}
        self._by_id: dict[UUID, PaymentRecord] = {}
        self._lock = Lock()

    def get_or_reserve(self, request: PaymentRequest, payment_id: UUID) -> tuple[bool, PaymentRecord]:
        key = (request.wallet_id, request.idempotency_key)
        with self._lock:
            if key in self._by_key:
                return False, self._by_key[key]
            record = PaymentRecord(payment_id, request.fingerprint(), PaymentStatus.INITIATED)
            self._by_key[key] = record
            self._by_id[payment_id] = record
            return True, record

    def save_status(self, payment_id: UUID, status: PaymentStatus) -> None:
        with self._lock:
            self._by_id[payment_id].status = status