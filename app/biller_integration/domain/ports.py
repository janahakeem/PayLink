"""Ports and data contracts for the Biller Integration module."""

from dataclasses import dataclass
from decimal import Decimal
from typing import Protocol

from app.payments.domain.ports import BillerCallResult


class BillerIntegrationError(Exception):
    """Base error raised when a biller integration fails."""


class BillerUnavailableError(BillerIntegrationError):
    """Raised when a biller inquiry or configuration lookup cannot succeed."""


class UnknownBillerAdapterError(BillerIntegrationError):
    """Raised when no adapter is registered for a biller."""


@dataclass(frozen=True)
class InquiryResult:
    biller_code: str
    bill_reference: str
    amount_due: Decimal | None
    is_verified: bool
    message: str = ""


class BillerAdapter(Protocol):
    """Unified interface hiding each external biller's protocol and format."""

    def inquire(self, bill_reference: str) -> InquiryResult: ...

    def pay(
        self, payment_ref: str, bill_reference: str, amount: Decimal
    ) -> BillerCallResult: ...

    def query(self, payment_ref: str) -> BillerCallResult: ...
