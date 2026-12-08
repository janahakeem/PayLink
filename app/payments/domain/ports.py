"""Types and interfaces for the payments module (domain layer, no database).

Wallet names follow written spec. BillerPort is PROPOSED."""

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from enum import Enum
from typing import Protocol
from uuid import UUID

from app.payments.domain.lifecycle import PaymentStatus


class InsufficientFunds(Exception):
    """Available balance is lower than the amount to hold.
    TODO: replace with app.common.errors.InsufficientFunds once member 1 merges it."""


class HoldNotFound(Exception):
    """No open hold exists for this payment reference."""


class IdempotencyConflict(Exception):
    """The same idempotency key was reused with different payment details."""


class PaymentInProgress(Exception):
    """The first request with this key has not finished yet."""


class BillerOutcome(str, Enum):
    CONFIRMED = "confirmed"
    REFUSED = "refused"
    TIMEOUT = "timeout"


@dataclass(frozen=True)
class PaymentRequest:
    wallet_id: str
    bill_reference: str
    amount: Decimal
    fee: Decimal
    idempotency_key: str

    def __post_init__(self) -> None:
        for name in ("amount", "fee"):
            if not isinstance(getattr(self, name), Decimal):
                raise TypeError(f"{name} must be Decimal, never float")

    @property
    def total(self) -> Decimal:
        return self.amount + self.fee

    def fingerprint(self) -> tuple:
        return (self.wallet_id, self.bill_reference, self.amount, self.fee)


@dataclass(frozen=True)
class PaymentResult:
    payment_id: UUID
    status: PaymentStatus


@dataclass
class PaymentRecord:
    payment_id: UUID
    fingerprint: tuple
    status: PaymentStatus


@dataclass(frozen=True)
class UnknownItem:
    payment_id: UUID
    payment_ref: str
    wallet_id: str
    amount: Decimal
    fee: Decimal
    unknown_since: datetime
    retry_count: int


class WalletPort(Protocol):
    def hold(self, wallet_id: str, amount: Decimal, payment_ref: str) -> None: ...

    def release_hold(self, payment_ref: str) -> None: ...

    def capture(self, payment_ref: str, biller_amount: Decimal, fee_amount: Decimal) -> None: ...


class BillerPort(Protocol):
    def send(self, payment_ref: str, bill_reference: str, amount: Decimal) -> BillerOutcome: ...

    def query(self, payment_ref: str) -> BillerOutcome:
        """PROPOSED: ask the biller what happened to an earlier send."""
        ...


class IdempotencyStore(Protocol):
    def get_or_reserve(self, request: PaymentRequest, payment_id: UUID) -> tuple[bool, PaymentRecord]: ...

    def save_status(self, payment_id: UUID, status: PaymentStatus) -> None: ...

    def mark_unknown(self, payment_id: UUID, at: datetime) -> None: ...

    def list_unknown(self) -> list[UnknownItem]: ...

    def save_retry(self, payment_id: UUID, retry_count: int) -> None: ...