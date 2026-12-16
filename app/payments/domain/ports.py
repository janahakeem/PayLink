"""Types and interfaces for the payments module (domain layer, no database).

Wallet calls follow service.py. Errors come from app/common/errors.py.
BillerPort is still PROPOSED."""

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from enum import Enum
from typing import Protocol
from uuid import UUID

from app.payments.domain.lifecycle import PaymentStatus


class IdempotencyConflict(Exception):
    """The same idempotency key was reused with different payment details."""


class PaymentInProgress(Exception):
    """The first request with this key has not finished yet."""


class BillerOutcome(str, Enum):
    CONFIRMED = "confirmed"
    ACCEPTED = "accepted"
    REFUSED = "refused"
    TIMEOUT = "timeout"


@dataclass(frozen=True)
class BillerCallResult:
    """Outcome and optional biller reason/code returned by a biller adapter."""

    outcome: BillerOutcome
    reason: str = ""


class FinalOutcome(str, Enum):
    """Customer-visible outcomes that have a notification template."""

    COMPLETED = "COMPLETED"
    FAILED = "FAILED"


class FraudChecker(Protocol):
    """Port for pre-hold payment fraud validation."""

    def check(
        self,
        wallet_id: UUID,
        amount: Decimal,
        occurred_at: datetime | None = None,
        *,
        agent_id: UUID | None = None,
        payment_id: UUID | None = None,
        is_replay: bool = False,
    ) -> None:
        """Raise FraudRejection when a payment violates fraud rules."""


@dataclass(frozen=True)
class PaymentRequest:
    wallet_id: UUID
    bill_reference: str
    amount: Decimal
    fee: Decimal
    idempotency_key: str
    agent_id: UUID | None = None
    biller_code: str = ""
    service_id: UUID | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.wallet_id, UUID):
            raise TypeError("wallet_id must be a UUID, as in member 1's WalletService")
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
    replayed: bool = False
    reason: str = ""


@dataclass
class PaymentRecord:
    payment_id: UUID
    fingerprint: tuple
    status: PaymentStatus
    service_id: UUID | None = None


@dataclass(frozen=True)
class UnknownItem:
    payment_id: UUID
    payment_ref: str
    wallet_id: UUID
    amount: Decimal
    fee: Decimal
    unknown_since: datetime
    retry_count: int
    agent_id: UUID | None = None
    customer_id: UUID | None = None
    biller_code: str = ""
    bill_reference: str = ""


class WalletPort(Protocol):
    def hold(self, wallet_id: UUID, amount: Decimal, payment_ref: str) -> None: ...

    def release_hold(self, payment_ref: str) -> None: ...

    def capture(
        self, payment_ref: str, biller_amount: Decimal, fee_amount: Decimal
    ) -> None: ...


class BillerPort(Protocol):
    def send(
        self, payment_ref: str, bill_reference: str, amount: Decimal
    ) -> BillerOutcome: ...

    def query(self, payment_ref: str) -> BillerOutcome: ...


class IdempotencyStore(Protocol):
    def get_or_reserve(
        self, request: PaymentRequest, payment_id: UUID
    ) -> tuple[bool, PaymentRecord]: ...

    def save_status(self, payment_id: UUID, status: PaymentStatus) -> None: ...

    def mark_unknown(self, payment_id: UUID, at: datetime) -> None: ...

    def list_unknown(self) -> list[UnknownItem]: ...

    def save_retry(self, payment_id: UUID, retry_count: int) -> None: ...


class FeeQuoter(Protocol):
    """Satisfied by app.fees.domain.fee_calculator.FeeCalculator as it is."""

    def calculate_fee(
        self, biller: str, amount: Decimal, paid_at: datetime
    ) -> Decimal: ...


class PaymentNotifier(Protocol):
    """Port for notifications. The real adapter is written once dispatcher.py is shared."""

    def payment_finished(
        self,
        customer_id: UUID,
        payment_id: UUID,
        outcome: FinalOutcome,
        amount: Decimal,
        reason: str,
    ) -> None: ...


class CommissionPayoutPort(Protocol):
    """Port for crediting agent commission when a payment completes."""

    def award_if_eligible(
        self,
        *,
        agent_wallet_id: UUID | None,
        payment_id: UUID,
        status: str,
        fee: Decimal,
        replayed: bool = False,
    ) -> Decimal: ...