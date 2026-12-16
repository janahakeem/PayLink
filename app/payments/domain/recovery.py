"""Re-checks Unknown payments on schedule. Never sends a new charge."""

import logging
from datetime import datetime

from app.payments.domain.lifecycle import PaymentStatus, transition
from app.payments.domain.ports import (
    BillerOutcome,
    BillerPort,
    CommissionPayoutPort,
    FinalOutcome,
    IdempotencyStore,
    PaymentNotifier,
    UnknownItem,
    WalletPort,
)
from app.payments.domain.retry_policy import next_retry_due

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

    def run_due(self, now: datetime) -> int:
        """Re-check every Unknown payment whose retry is due. Returns how many were checked."""
        checked = 0
        for item in self._store.list_unknown():
            due = next_retry_due(item.unknown_since, item.retry_count)
            if due is None or now < due:
                continue
            checked += 1
            answer = self._biller.query(item.payment_ref)
            if answer is BillerOutcome.CONFIRMED:
                self._wallet.capture(item.payment_ref, item.amount, item.fee)
                self._store.save_status(item.payment_id, PaymentStatus.COMPLETED)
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
            elif answer is BillerOutcome.REFUSED:
                status = transition(PaymentStatus.UNKNOWN, "biller_refused")
                self._wallet.release_hold(item.payment_ref)
                status = transition(status, "hold_released")
                self._store.save_status(item.payment_id, status)
                self._announce(
                    item, FinalOutcome.FAILED, "the biller did not accept the payment"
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
