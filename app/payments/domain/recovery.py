"""Re-checks Unknown payments on schedule. Never sends a new charge."""

from datetime import datetime

from app.payments.domain.lifecycle import PaymentStatus, transition
from app.payments.domain.ports import (
    BillerOutcome,
    BillerPort,
    CommissionPayoutPort,
    IdempotencyStore,
    WalletPort,
)
from app.payments.domain.retry_policy import next_retry_due


class RecoveryService:
    def __init__(
        self,
        store: IdempotencyStore,
        wallet: WalletPort,
        biller: BillerPort,
        commission_payout: CommissionPayoutPort | None = None,
    ) -> None:
        self._store = store
        self._wallet = wallet
        self._biller = biller
        self._commission_payout = commission_payout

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
            elif answer is BillerOutcome.REFUSED:
                status = transition(PaymentStatus.UNKNOWN, "biller_refused")
                self._wallet.release_hold(item.payment_ref)
                status = transition(status, "hold_released")
                self._store.save_status(item.payment_id, status)
            else:
                self._store.save_retry(item.payment_id, item.retry_count + 1)
        return checked
