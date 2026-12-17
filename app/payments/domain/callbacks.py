"""Asynchronous biller callback processing domain rules (US-14, Hard Case #6)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from enum import Enum
from typing import Any, Protocol
from uuid import UUID

from app.payments.domain.lifecycle import PaymentStatus, transition
from app.payments.domain.ports import (
    CommissionPayoutPort,
    FinalOutcome,
    PaymentNotifier,
    WalletPort,
)


class CallbackOutcome(str, Enum):
    PROCESSED = "PROCESSED"
    DUPLICATE_IGNORED = "DUPLICATE_IGNORED"
    CONFLICTING = "CONFLICTING"


class UnauthenticatedCallback(Exception):
    """Raised when a biller callback fails authentication."""


class CallbackPaymentNotFound(Exception):
    """Raised when the referenced payment or biller does not exist."""


class InvalidCallbackPayload(ValueError):
    """Raised when callback fields cannot be mapped to a payment outcome."""


@dataclass(frozen=True)
class CallbackInput:
    biller_code: str
    event_id: str
    client_reference: str
    status: str
    payload: dict[str, Any]
    reason: str = ""
    is_authenticated: bool = True


@dataclass(frozen=True)
class CallbackPaymentRecord:
    payment_id: UUID
    biller_id: UUID
    wallet_id: UUID
    customer_id: UUID
    agent_id: UUID | None
    amount: Decimal
    service_fee: Decimal
    status: PaymentStatus


@dataclass(frozen=True)
class CallbackResult:
    outcome: CallbackOutcome
    payment_id: UUID
    payment_status: PaymentStatus


class CallbackStore(Protocol):
    def get_biller_id(self, biller_code: str) -> UUID | None: ...

    def has_event(self, biller_id: UUID, event_id: str) -> bool: ...

    def log_duplicate(
        self,
        biller_code: str,
        biller_id: UUID,
        event_id: str,
        payment_id: UUID,
        payload: dict[str, Any],
    ) -> None: ...

    def get_payment_for_update(self, payment_id: UUID) -> CallbackPaymentRecord | None: ...

    def record_conflict(
        self,
        biller_code: str,
        biller_id: UUID,
        event_id: str,
        payment_id: UUID,
        payload: dict[str, Any],
        incoming_status: str,
        current_status: PaymentStatus,
    ) -> None: ...

    def apply_resolution(
        self,
        biller_code: str,
        biller_id: UUID,
        event_id: str,
        payment_id: UUID,
        payload: dict[str, Any],
        from_status: PaymentStatus,
        transitions: list[tuple[PaymentStatus, str]],
        final_status: PaymentStatus,
        audit_reason: str,
        occurred_at: datetime,
    ) -> None: ...


def parse_payment_id(client_reference: str) -> UUID:
    raw = (
        client_reference[4:]
        if client_reference.startswith("PAY-")
        else client_reference
    )
    return UUID(raw)


class BillerCallbackService:
    """Handles async biller callbacks idempotently and enforces payment state rules."""

    def __init__(
        self,
        store: CallbackStore,
        wallet: WalletPort,
        notifier: PaymentNotifier | None = None,
        commission_payout: CommissionPayoutPort | None = None,
        clock=None,
    ) -> None:
        self._store = store
        self._wallet = wallet
        self._notifier = notifier
        self._commission_payout = commission_payout
        self._clock = clock

    def process(self, data: CallbackInput) -> CallbackResult:
        if not data.is_authenticated:
            raise UnauthenticatedCallback("Callback authentication failed")

        normalized_status = data.status.strip().lower()
        if normalized_status not in {"success", "failed"}:
            raise InvalidCallbackPayload(f"Unsupported callback status '{data.status}'")

        try:
            payment_id = parse_payment_id(data.client_reference)
        except ValueError as exc:
            raise CallbackPaymentNotFound("Invalid clientReference") from exc

        biller_id = self._store.get_biller_id(data.biller_code)
        if biller_id is None:
            raise CallbackPaymentNotFound(f"Unknown biller {data.biller_code}")

        if self._store.has_event(biller_id, data.event_id):
            self._store.log_duplicate(
                data.biller_code, biller_id, data.event_id, payment_id, data.payload
            )
            record = self._store.get_payment_for_update(payment_id)
            if record is None:
                raise CallbackPaymentNotFound(str(payment_id))
            return CallbackResult(
                CallbackOutcome.DUPLICATE_IGNORED, payment_id, record.status
            )

        record = self._store.get_payment_for_update(payment_id)
        if record is None:
            raise CallbackPaymentNotFound(str(payment_id))

        if record.status in {
            PaymentStatus.COMPLETED,
            PaymentStatus.REFUNDED,
            PaymentStatus.REJECTED,
        }:
            self._store.record_conflict(
                data.biller_code,
                biller_id,
                data.event_id,
                payment_id,
                data.payload,
                normalized_status,
                record.status,
            )
            return CallbackResult(
                CallbackOutcome.CONFLICTING, payment_id, record.status
            )

        payment_ref = f"PAY-{payment_id}"
        now = self._clock() if self._clock is not None else datetime.now().astimezone()

        if normalized_status == "success":
            final_status = transition(record.status, "biller_confirmed")
            self._wallet.capture(payment_ref, record.amount, record.service_fee)
            self._store.apply_resolution(
                biller_code=data.biller_code,
                biller_id=biller_id,
                event_id=data.event_id,
                payment_id=payment_id,
                payload=data.payload,
                from_status=record.status,
                transitions=[(final_status, "BILLER_CONFIRMED")],
                final_status=final_status,
                audit_reason="BILLER_CONFIRMED",
                occurred_at=now,
            )
            if self._commission_payout is not None and record.agent_id is not None:
                self._commission_payout.award_if_eligible(
                    agent_wallet_id=record.wallet_id,
                    payment_id=payment_id,
                    status=final_status.value,
                    fee=record.service_fee,
                )
            if self._notifier is not None:
                self._notifier.payment_finished(
                    record.customer_id,
                    payment_id,
                    FinalOutcome.COMPLETED,
                    record.amount,
                    "",
                )
            return CallbackResult(CallbackOutcome.PROCESSED, payment_id, final_status)

        failed = transition(record.status, "biller_refused")
        self._wallet.release_hold(payment_ref)
        refunded = transition(failed, "hold_released")
        reason_text = data.reason or "the biller did not accept the payment"
        self._store.apply_resolution(
            biller_code=data.biller_code,
            biller_id=biller_id,
            event_id=data.event_id,
            payment_id=payment_id,
            payload=data.payload,
            from_status=record.status,
            transitions=[(failed, "BILLER_REFUSED"), (refunded, "HOLD_RELEASED")],
            final_status=refunded,
            audit_reason="BILLER_REFUSED",
            occurred_at=now,
        )
        if self._notifier is not None:
            self._notifier.payment_finished(
                record.customer_id,
                payment_id,
                FinalOutcome.FAILED,
                record.amount,
                reason_text,
            )
        return CallbackResult(CallbackOutcome.PROCESSED, payment_id, refunded)
