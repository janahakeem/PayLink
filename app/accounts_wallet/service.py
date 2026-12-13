import json
from decimal import Decimal
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.engine import Engine

from app.common.errors import HoldNotFound, InsufficientFunds, WalletError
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

    def get_transactions(self, wallet_id: UUID) -> list[dict]:
        """Return the wallet's ledger entries, oldest first (transaction history)."""
        with self._engine.connect() as conn:
            rows = conn.execute(
                text(
                    "SELECT entry_type, balance_type, amount, reference, created_at "
                    "FROM ledger_entries WHERE wallet_id = :w "
                    "ORDER BY created_at, "
                    "CASE entry_type WHEN 'HOLD' THEN 0 ELSE 1 END, "
                    "CASE balance_type WHEN 'AVAILABLE' THEN 0 ELSE 1 END"
                ),
                {"w": wallet_id},
            ).all()
        return [
            {
                "entry_type": r.entry_type,
                "balance_type": r.balance_type,
                "amount": Decimal(r.amount),
                "reference": r.reference,
                "created_at": r.created_at,
            }
            for r in rows
        ]

    def hold(self, wallet_id: UUID, amount: Decimal, payment_ref: str) -> None:
        """Move amount from available to held, atomically.

        Locks the wallet row first so concurrent holds are serialized.
        Raises InsufficientFunds if available balance is less than amount.
        """
        with self._engine.begin() as conn:
            # Lock the wallet row so concurrent holds run one after the other
            self._lock_wallet(conn, wallet_id)
            if self._balance(conn, wallet_id)["available"] < amount:
                raise InsufficientFunds(f"wallet {wallet_id} cannot hold {amount}")
            for balance_type, signed in (("AVAILABLE", -amount), ("HELD", amount)):
                self._insert_entry(
                    conn, wallet_id, "HOLD", balance_type, signed, payment_ref
                )
            self._audit_balance(conn, wallet_id, "HOLD", payment_ref)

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
                raise ValueError(
                    f"Payment reference {payment_ref} belongs to multiple wallets"
                )

            wallet_id, held_amount = hold_rows[0]
            held_amount = Decimal(held_amount)

            if held_amount <= 0:
                raise ValueError(
                    f"No positive held amount found for payment {payment_ref}"
                )

            # Serialize release operations for this wallet.
            self._lock_wallet(conn, wallet_id)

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
                self._insert_entry(
                    conn, wallet_id, "RELEASE", balance_type, signed, payment_ref
                )
            self._audit_balance(conn, wallet_id, "RELEASE", payment_ref)

    def capture(
        self, payment_ref: str, biller_amount: Decimal, fee_amount: Decimal
    ) -> None:
        """Turn the hold into a final charge.

        Customer HELD -total, BILLER_SETTLEMENT AVAILABLE +biller_amount,
        FEE_INCOME AVAILABLE +fee_amount. Entries sum to zero.
        """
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
            self._lock_wallet(conn, wallet_id)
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
            # amount <> 0 is enforced by a CHECK, so skip a zero fee (promotion)
            if fee_amount != 0:
                entries.append((FEE_INCOME_WALLET_ID, "FEE", "AVAILABLE", fee_amount))
            for w, entry_type, balance_type, amount in entries:
                self._insert_entry(
                    conn, w, entry_type, balance_type, amount, payment_ref
                )
            self._audit_balance(conn, wallet_id, "CAPTURE", payment_ref)

    _CREDIT_REASONS = {"TOPUP", "REFUND", "COMMISSION"}

    def credit(
        self,
        wallet_id: UUID,
        amount: Decimal,
        reason: str,
        reference: str,
    ) -> None:
        """Add money to available (top-up, refund, agent commission).

        Idempotent: the same (wallet, reason, reference) is applied once.
        """
        if amount <= 0:
            raise WalletError("credit amount must be positive")
        if reason not in self._CREDIT_REASONS:
            raise WalletError(f"unknown credit reason {reason}")
        with self._engine.begin() as conn:
            self._lock_wallet(conn, wallet_id)
            already = conn.execute(
                text(
                    "SELECT 1 FROM ledger_entries WHERE wallet_id = :w "
                    "AND entry_type = :t AND balance_type = 'AVAILABLE' "
                    "AND reference = :r"
                ),
                {"w": wallet_id, "t": reason, "r": reference},
            ).first()
            if already is not None:
                return
            self._insert_entry(conn, wallet_id, reason, "AVAILABLE", amount, reference)
            self._audit_balance(conn, wallet_id, "CREDIT", reference)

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

    @staticmethod
    def _insert_entry(
        conn, wallet_id, entry_type, balance_type, amount, reference
    ) -> None:
        """Append one signed ledger entry."""
        conn.execute(
            text(
                "INSERT INTO ledger_entries (entry_id, wallet_id, entry_type, "
                "balance_type, amount, reference) "
                "VALUES (gen_random_uuid(), :w, :t, :b, :a, :r)"
            ),
            {
                "w": wallet_id,
                "t": entry_type,
                "b": balance_type,
                "a": amount,
                "r": reference,
            },
        )

    @staticmethod
    def _lock_wallet(conn, wallet_id: UUID) -> None:
        """Lock the wallet row until the transaction ends (serializes money moves)."""
        conn.execute(
            text("SELECT 1 FROM wallets WHERE wallet_id = :w FOR UPDATE"),
            {"w": wallet_id},
        )


    @staticmethod
    def _audit(conn, wallet_id: UUID, action: str, reason: str, after_state: dict) -> None:
        """Append an audit record in the caller's transaction."""
        conn.execute(
            text(
                "INSERT INTO audit_logs (audit_id, actor_id, actor_type, action, "
                "entity_type, entity_id, reason, after_state) "
                "VALUES (gen_random_uuid(), NULL, 'SYSTEM', :a, 'WALLET', :w, :r, "
                "CAST(:s AS JSONB))"
            ),
            {"a": action, "w": wallet_id, "r": reason, "s": json.dumps(after_state)},
        )

    def _audit_balance(self, conn, wallet_id: UUID, action: str, reason: str) -> None:
        """Audit with the wallet balance as it is after the money move."""
        balance = self._balance(conn, wallet_id)
        self._audit(
            conn, wallet_id, action, reason,
            {k: str(v) for k, v in balance.items()},
        )
