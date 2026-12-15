from datetime import datetime
from typing import Callable
from uuid import uuid4

from app.common.domain.clock import CAIRO_TZ
from app.common.errors import InsufficientFunds
from app.fraud.domain.chain import FraudRejection
from app.payements.domain.ports import FraudChecker
from app.payments.domain.lifecycle import PaymentStatus, transition
from app.payments.domain.ports import (
    BillerOutcome,
    BillerPort,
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
        fraud_checker: FraudChecker | None = None,
        clock: Callable[[], datetime] | None = None,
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
        status = self._run(request, record)
        if status is PaymentStatus.UNKNOWN:
            self._store.mark_unknown(record.payment_id, self._clock())
        else:
            self._store.save_status(record.payment_id, status)
        return PaymentResult(record.payment_id, status)

    def _answer_repeat(
        self, request: PaymentRequest, record: PaymentRecord
    ) -> PaymentResult:
        if record.fingerprint != request.fingerprint():
            raise IdempotencyConflict("key reused with different payment details")
        if record.status is PaymentStatus.INITIATED:
            raise PaymentInProgress("first request with this key is still running")
        return PaymentResult(record.payment_id, record.status, replayed=True)

    def _run(self, request: PaymentRequest, record: PaymentRecord) -> PaymentStatus:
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
            except FraudRejection:
                return transition(status, "checks_failed")
        try:
            self._wallet.hold(request.wallet_id, request.total, payment_ref)
        except InsufficientFunds:
            return transition(status, "checks_failed")
        status = transition(status, "funds_ok")
        status = transition(status, "sent_to_biller")
        outcome = self._biller.send(payment_ref, request.bill_reference, request.amount)
        status = transition(status, _OUTCOME_EVENT[outcome])
        if status is PaymentStatus.COMPLETED:
            self._wallet.capture(payment_ref, request.amount, request.fee)
        elif status is PaymentStatus.FAILED:
            self._wallet.release_hold(payment_ref)
            status = transition(status, "hold_released")
        return status
