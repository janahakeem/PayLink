from decimal import Decimal
from uuid import UUID
from sqlalchemy.engine import Engine


class WalletService:
    """Public interface of the Accounts & Wallet module.

    Other modules (payments, fees) must call only these methods.
    """
    def __init__(self, engine: Engine) -> None:
        self._engine = engine


    def get_balance(self, wallet_id: UUID) -> dict[str, Decimal]:
        """Return {'available': Decimal, 'held': Decimal}."""
        raise NotImplementedError

    def hold(self, wallet_id: UUID, amount: Decimal, payment_ref: str) -> None:
        """Move amount from available to held. Raise InsufficientFunds if not enough."""
        raise NotImplementedError

    def release_hold(self, payment_ref: str) -> None:
        """Move the held amount back to available (failed payment)."""
        raise NotImplementedError

    def capture(
        self,
        payment_ref: str,
        biller_amount: Decimal,
        fee_amount: Decimal,
    ) -> None:
        """Turn the hold into a final charge: biller gets biller_amount, PayLink gets fee_amount."""
        raise NotImplementedError

    def credit(
        self,
        wallet_id: UUID,
        amount: Decimal,
        reason: str,
        reference: str,
    ) -> None:
        """Add money to available (top-up, refund, agent commission)."""
        raise NotImplementedError