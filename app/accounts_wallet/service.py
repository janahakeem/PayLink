from decimal import Decimal
from sqlalchemy import text
from uuid import UUID
from sqlalchemy.engine import Engine
from app.common.errors import InsufficientFunds
from app.common.errors import HoldNotFound
from app.common.errors import WalletError
from app.common.system_accounts import (
    BILLER_SETTLEMENT_WALLET_ID,
    FEE_INCOME_WALLET_ID,
)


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
        with self._engine.begin() as conn:
            # Find the wallet and the amount originally moved to HELD.
            hold_rows = conn.execute(
                text(
                    "SELECT wallet_id, SUM(amount) "
                    "FROM ledger_entries "
                    "WHERE reference = :r "
                    "AND entry_type = 'HOLD' "
                    "AND balance_type = 'HELD' "
                    "GROUP BY wallet_id"
                ),
                {"r": payment_ref},
            ).all()

            if not hold_rows:
                raise HoldNotFound(f"No hold found for payment {payment_ref}")
            if len(hold_rows) != 1:
                raise ValueError(f"Payment reference {payment_ref} belongs to multiple wallets")

            wallet_id, held_amount = hold_rows[0]
            held_amount = Decimal(held_amount)

            if held_amount <= 0:
                raise ValueError(f"No positive held amount found for payment {payment_ref}")

            # Serialize release operations for this wallet.
            conn.execute(
                text("SELECT 1 FROM wallets WHERE wallet_id = :w FOR UPDATE"),
                {"w": wallet_id},
            )

            # If this payment was already released, do nothing.
            already_released = conn.execute(
                text(
                    "SELECT EXISTS ("
                    "SELECT 1 FROM ledger_entries "
                    "WHERE wallet_id = :w "
                    "AND reference = :r "
                    "AND entry_type = 'RELEASE'"
                    ")"
                ),
                {"w": wallet_id, "r": payment_ref},
            ).scalar_one()

            if already_released:
                return

            # A captured payment must not be released.
            already_captured = conn.execute(
                text(
                    "SELECT EXISTS ("
                    "SELECT 1 FROM ledger_entries "
                    "WHERE wallet_id = :w "
                    "AND reference = :r "
                    "AND entry_type = 'CAPTURE'"
                    ")"
                ),
                {"w": wallet_id, "r": payment_ref},
            ).scalar_one()

            if already_captured:
                raise ValueError(f"Payment {payment_ref} has already been captured")

            # Reverse the original hold using two new ledger entries.
            for balance_type, signed in (
                ("HELD", -held_amount),
                ("AVAILABLE", held_amount),
            ):
                conn.execute(
                    text(
                        "INSERT INTO ledger_entries "
                        "(entry_id, wallet_id, entry_type, balance_type, amount, reference) "
                        "VALUES (gen_random_uuid(), :w, 'RELEASE', :b, :a, :r)"
                    ),
                    {
                        "w": wallet_id,
                        "b": balance_type,
                        "a": signed,
                        "r": payment_ref,
                    },
                )

    def capture(
        self, payment_ref: str, biller_amount: Decimal, fee_amount: Decimal
    ) -> None:
        total = biller_amount + fee_amount
        with self._engine.begin() as conn:
            row = conn.execute(
                text(
                    "SELECT wallet_id, amount FROM ledger_entries "
                    "WHERE reference = :r AND entry_type = 'HOLD' "
                    "AND balance_type = 'HELD'"
                ),
                {"r": payment_ref},
            ).first()
            if row is None:
                raise HoldNotFound(f"no hold for {payment_ref}")
            wallet_id, held_amount = row

            # Lock the wallet so capture/release cannot run twice at once
            conn.execute(
                text("SELECT 1 FROM wallets WHERE wallet_id = :w FOR UPDATE"),
                {"w": wallet_id},
            )
            closed = conn.execute(
                text(
                    "SELECT 1 FROM ledger_entries WHERE reference = :r "
                    "AND entry_type IN ('RELEASE', 'CAPTURE') LIMIT 1"
                ),
                {"r": payment_ref},
            ).first()
            if closed is not None:
                raise HoldNotFound(f"hold {payment_ref} is already closed")

            if total != held_amount:
                raise WalletError(
                    f"capture total {total} does not match held {held_amount}"
                )

            entries = [
                (wallet_id, "CAPTURE", "HELD", -total),
                (BILLER_SETTLEMENT_WALLET_ID, "CAPTURE", "AVAILABLE", biller_amount),
            ]
            if fee_amount != 0:
                entries.append((FEE_INCOME_WALLET_ID, "FEE", "AVAILABLE", fee_amount))
            for w, entry_type, balance_type, amount in entries:
                conn.execute(
                    text(
                        "INSERT INTO ledger_entries (entry_id, wallet_id, entry_type, "
                        "balance_type, amount, reference) "
                        "VALUES (gen_random_uuid(), :w, :t, :b, :a, :r)"
                    ),
                    {"w": w, "t": entry_type, "b": balance_type, "a": amount, "r": payment_ref},
                )
    def credit(
        self,
        wallet_id: UUID,
        amount: Decimal,
        reason: str,
        reference: str,
    ) -> None:
        """Add money to available (top-up, refund, agent commission)."""
        raise NotImplementedError