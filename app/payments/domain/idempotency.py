from datetime import datetime
from typing import Callable
from uuid import UUID, uuid4

from app.common.domain.clock import CAIRO_TZ
from app.common.errors import InsufficientFunds
from app.fraud.domain.chain import FraudRejection
from app.payments.domain.lifecycle import PaymentStatus, transition
from app.payments.domain.ports import (
    BillerCallResult,
    BillerOutcome,
    BillerPort,
    FraudChecker,
    IdempotencyConflict,
    IdempotencyStore,
    PaymentInProgress,
    PaymentRecord,
    PaymentRequest,
    PaymentResult,
    WalletPort,
)

_OUTCOME_EVENT = {
    BillerOutcome.CONFIRMED: "biller_confirmed",
    BillerOutcome.REFUSED: "biller_refused",
    BillerOutcome.TIMEOUT: "timeout",
}


class PaymentService:
    def __init__(
        self,
        store: IdempotencyStore,
        wallet: WalletPort,
        biller: BillerPort,
        clock: Callable[[], datetime] | None = None,
        fraud_checker: FraudChecker | None = None,
    ) -> None:
        self._store = store
        self._wallet = wallet
        self._biller = biller
        self._clock = clock or (lambda: datetime.now(CAIRO_TZ))
        self._fraud_checker = fraud_checker

    def submit(self, request: PaymentRequest) -> PaymentResult:
        created, record = self._store.get_or_reserve(request, uuid4())
        if not created:
            return self._answer_repeat(request, record)
        status, reason = self._run(request, record)
        return PaymentResult(record.payment_id, status, reason=reason)

    def _answer_repeat(
        self, request: PaymentRequest, record: PaymentRecord
    ) -> PaymentResult:
        if record.fingerprint != request.fingerprint():
            raise IdempotencyConflict("key reused with different payment details")
        if (
            record.service_id is not None
            and request.service_id is not None
            and record.service_id != request.service_id
        ):
            raise IdempotencyConflict("key reused with different biller service")
        if record.status in (PaymentStatus.INITIATED, PaymentStatus.FUNDS_HELD):
            raise PaymentInProgress("first request with this key is still running")
        return PaymentResult(record.payment_id, record.status, replayed=True)

    def _persist_transition(
        self, payment_id: UUID, next_status: PaymentStatus, reason: str
    ) -> None:
        if hasattr(self._store, "save_transition"):
            self._store.save_transition(payment_id, next_status, reason)
        else:
            self._store.save_status(payment_id, next_status)

    def _call_biller(self, request: PaymentRequest, payment_ref: str) -> BillerCallResult:
        try:
            if request.biller_code and hasattr(self._biller, "send_payment"):
                result = self._biller.send_payment(
                    request.biller_code,
                    payment_ref,
                    request.bill_reference,
                    request.amount,
                )
                if isinstance(result, BillerCallResult):
                    return result
                return BillerCallResult(result)
            outcome = self._biller.send(
                payment_ref, request.bill_reference, request.amount
            )
            if isinstance(outcome, BillerCallResult):
                return outcome
            return BillerCallResult(outcome)
        except TimeoutError:
            return BillerCallResult(BillerOutcome.TIMEOUT, "BILLER_TIMEOUT")

    def _run(
        self, request: PaymentRequest, record: PaymentRecord
    ) -> tuple[PaymentStatus, str]:
        payment_ref = f"PAY-{record.payment_id}"
        status = PaymentStatus.INITIATED
        if self._fraud_checker is not None:
            occurred_at = self._clock() if self._clock is not None else None
            try:
                self._fraud_checker.check(
                    wallet_id=request.wallet_id,
                    amount=request.amount,
                    occurred_at=occurred_at,
                    agent_id=request.agent_id,
                    payment_id=record.payment_id,
                )
            except FraudRejection as exc:
                status = transition(status, "checks_failed")
                self._persist_transition(record.payment_id, status, exc.code[:60])
                return status, str(exc)
        try:
            self._wallet.hold(request.wallet_id, request.total, payment_ref)
        except InsufficientFunds as exc:
            status = transition(status, "checks_failed")
            self._persist_transition(record.payment_id, status, "INSUFFICIENT_FUNDS")
            return status, str(exc)
        status = transition(status, "funds_ok")
        self._persist_transition(record.payment_id, status, "FUNDS_HELD")
        status = transition(status, "sent_to_biller")
        self._persist_transition(record.payment_id, status, "SENT_TO_BILLER")
        call_result = self._call_biller(request, payment_ref)
        if call_result.outcome is BillerOutcome.ACCEPTED:
            return status, call_result.reason
        status = transition(status, _OUTCOME_EVENT[call_result.outcome])
        if status is PaymentStatus.COMPLETED:
            self._wallet.capture(payment_ref, request.amount, request.fee)
            self._persist_transition(record.payment_id, status, "BILLER_CONFIRMED")
            return status, ""
        if status is PaymentStatus.FAILED:
            self._persist_transition(record.payment_id, status, "BILLER_REFUSED")
            self._wallet.release_hold(payment_ref)
            status = transition(status, "hold_released")
            self._persist_transition(record.payment_id, status, "HOLD_RELEASED")
            return status, call_result.reason
        if status is PaymentStatus.UNKNOWN:
            self._store.mark_unknown(record.payment_id, self._clock())
            return status, call_result.reason
        self._persist_transition(record.payment_id, status, "STATE_CHANGED")
        return status, call_result.reason
