from decimal import Decimal
from sqlalchemy import text
from uuid import UUID
from sqlalchemy.engine import Engine
from app.common.errors import InsufficientFunds


class WalletService:
    """Public interface of the Accounts & Wallet module.

    Other modules (payments, fees) must call only these methods.
    """
    def __init__(self, engine: Engine) -> None:
        self._engine = engine


    def get_balance(self, wallet_id: UUID) -> dict[str, Decimal]:
        """Return {'available': Decimal, 'held': Decimal}, computed from the ledger."""
        with self._engine.connect() as conn:
            return self._balance(conn, wallet_id)

    def hold(self, wallet_id: UUID, amount: Decimal, payment_ref: str) -> None:
        """Move amount from available to held, atomically.

        Locks the wallet row first so concurrent holds are serialized.
        Raises InsufficientFunds if available balance is less than amount.
        """
        with self._engine.begin() as conn:
            # Lock the wallet row so concurrent holds run one after the other
            conn.execute(
                text("SELECT 1 FROM wallets WHERE wallet_id = :w FOR UPDATE"),
                {"w": wallet_id},
            )
            if self._balance(conn, wallet_id)["available"] < amount:
                raise InsufficientFunds(f"wallet {wallet_id} cannot hold {amount}")
            for balance_type, signed in (("AVAILABLE", -amount), ("HELD", amount)):
                conn.execute(
                    text(
                        "INSERT INTO ledger_entries (entry_id, wallet_id, entry_type, "
                        "balance_type, amount, reference) "
                        "VALUES (gen_random_uuid(), :w, 'HOLD', :b, :a, :r)"
                    ),
                    {"w": wallet_id, "b": balance_type, "a": signed, "r": payment_ref},
                )

    @staticmethod
    def _balance(conn, wallet_id: UUID) -> dict[str, Decimal]:
        """Sum signed ledger entries per balance type for one wallet."""
        rows = conn.execute(
            text(
                "SELECT balance_type, COALESCE(SUM(amount), 0) "
                "FROM ledger_entries WHERE wallet_id = :w GROUP BY balance_type"
            ),
            {"w": wallet_id},
        ).all()
        result = {"available": Decimal("0.00"), "held": Decimal("0.00")}
        for balance_type, total in rows:
            result[balance_type.lower()] = Decimal(total)
        return result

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