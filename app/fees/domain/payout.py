"""Agent commission payout domain service (US-17 / FR-17)."""

from decimal import Decimal
from typing import Protocol
from uuid import UUID

ZERO_COMMISSION = Decimal("0.00")
COMMISSION_REASON = "COMMISSION"


class CommissionQuoter(Protocol):
    """Port for computing agent commission from a service fee."""

    def calculate_commission(self, fee: Decimal) -> Decimal: ...


class CommissionWallet(Protocol):
    """Port for crediting an agent's wallet with commission."""

    def credit(
        self, wallet_id: UUID, amount: Decimal, reason: str, reference: str
    ) -> None: ...


class CommissionPayoutService:
    """Credits 40% agent commission only when an agent payment reaches COMPLETED."""

    def __init__(
        self, quoter: CommissionQuoter, wallet: CommissionWallet
    ) -> None:
        self._quoter = quoter
        self._wallet = wallet

    def award_if_eligible(
        self,
        *,
        agent_wallet_id: UUID | None,
        payment_id: UUID,
        status: str,
        fee: Decimal,
        replayed: bool = False,
    ) -> Decimal:
        if replayed or agent_wallet_id is None or status != "COMPLETED":
            return ZERO_COMMISSION

        commission = self._quoter.calculate_commission(fee)
        if commission <= ZERO_COMMISSION:
            return ZERO_COMMISSION

        self._wallet.credit(
            agent_wallet_id,
            commission,
            COMMISSION_REASON,
            f"COMM-{payment_id}",
        )
        return commission
