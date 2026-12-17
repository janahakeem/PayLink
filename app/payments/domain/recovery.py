"""Re-checks Unknown payments on schedule. Never sends a new charge."""

import logging
from datetime import datetime

from app.payments.domain.lifecycle import PaymentStatus, transition
from app.payments.domain.ports import (
    BillerCallResult,
    BillerOutcome,
    BillerPort,
    CommissionPayoutPort,
    FinalOutcome,
    IdempotencyStore,
    PaymentNotifier,
    UnknownItem,
    WalletPort,
)
from app.payments.domain.retry_policy import BILLER_TIMEOUT, next_retry_due

logger = logging.getLogger(__name__)


class RecoveryService:
    def __init__(
        self,
        store: IdempotencyStore,
        wallet: WalletPort,
        biller: BillerPort,
        commission_payout: CommissionPayoutPort | None = None,
        notifier: PaymentNotifier | None = None,
    ) -> None:
        self._store = store
        self._wallet = wallet
        self._biller = biller
        self._commission_payout = commission_payout
        self._notifier = notifier

    def _persist_transition(self, payment_id, next_status: PaymentStatus, reason: str) -> None:
        if hasattr(self._store, "save_transition"):
            self._store.save_transition(payment_id, next_status, reason)
        else:
            self._store.save_status(payment_id, next_status)

    def _query_biller(self, item: UnknownItem) -> BillerCallResult:
        try:
            if item.biller_code and hasattr(self._biller, "query_payment"):
                result = self._biller.query_payment(item.biller_code, item.payment_ref)
                if isinstance(result, BillerCallResult):
                    return result
                return BillerCallResult(result)
            outcome = self._biller.query(item.payment_ref)
            if isinstance(outcome, BillerCallResult):
                return outcome
            return BillerCallResult(outcome)
        except TimeoutError:
            return BillerCallResult(BillerOutcome.TIMEOUT, "BILLER_TIMEOUT")

    def expire_stale_sent_to_biller(self, now: datetime) -> int:
        """Move SENT_TO_BILLER payments past the 10s timeout into UNKNOWN."""
        if not hasattr(self._store, "list_stale_sent_to_biller"):
            return 0
        cutoff = now - BILLER_TIMEOUT
        expired = 0
        for payment_id in self._store.list_stale_sent_to_biller(cutoff):
            self._store.mark_unknown(payment_id, now)
            expired += 1
        return expired

    def run_due(self, now: datetime) -> int:
        """Re-check every Unknown payment whose retry is due. Returns how many were checked."""
        checked = 0
        for item in self._store.list_unknown():
            due = next_retry_due(item.unknown_since, item.retry_count)
            if due is None or now < due:
                continue
            checked += 1
            result = self._query_biller(item)
            if result.outcome is BillerOutcome.CONFIRMED:
                next_status = transition(PaymentStatus.UNKNOWN, "biller_confirmed")
                self._wallet.capture(item.payment_ref, item.amount, item.fee)
                self._persist_transition(item.payment_id, next_status, "BILLER_CONFIRMED")
                if self._commission_payout is not None:
                    self._commission_payout.award_if_eligible(
                        agent_wallet_id=(
                            item.wallet_id if item.agent_id is not None else None
                        ),
                        payment_id=item.payment_id,
                        status=PaymentStatus.COMPLETED.value,
                        fee=item.fee,
                    )
                self._announce(item, FinalOutcome.COMPLETED, "")
            elif result.outcome is BillerOutcome.REFUSED:
                failed = transition(PaymentStatus.UNKNOWN, "biller_refused")
                self._persist_transition(item.payment_id, failed, "BILLER_REFUSED")
                self._wallet.release_hold(item.payment_ref)
                refunded = transition(failed, "hold_released")
                self._persist_transition(item.payment_id, refunded, "HOLD_RELEASED")
                self._announce(
                    item,
                    FinalOutcome.FAILED,
                    result.reason or "the biller did not accept the payment",
                )
            else:
                self._store.save_retry(item.payment_id, item.retry_count + 1)
        return checked

    def _announce(
        self, item: UnknownItem, outcome: FinalOutcome, reason: str
    ) -> None:
        if self._notifier is None:
            return
        customer_id = item.customer_id or item.wallet_id
        try:
            self._notifier.payment_finished(
                customer_id,
                item.payment_id,
                outcome,
                item.amount,
                reason,
            )
        except Exception:
            logger.exception(
                "Failed to publish %s notification for recovered payment %s",
                outcome.value,
                item.payment_id,
            )
