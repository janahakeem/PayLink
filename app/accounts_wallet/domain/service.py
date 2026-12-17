import json
from decimal import Decimal
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.engine import Engine

from app.common.errors import HoldNotFound, InsufficientFunds, WalletError, WalletNotFound
from app.common.system_accounts import (
    BILLER_SETTLEMENT_WALLET_ID,
    FEE_INCOME_WALLET_ID,
)

# Audit "who" for money moves on PayLink's own wallets (US-25 E1).
SYSTEM_ACTOR_TYPE = "SYSTEM:PaymentSettlement"

# Structured audit "why" for each kind of ledger entry (US-25 N1).
_DEFAULT_REASONS = {
    "HOLD": "PAYMENT_HOLD",
    "RELEASE": "PAYMENT_RELEASE",
    "CAPTURE": "PAYMENT_CAPTURE",
    "FEE": "SERVICE_FEE",
    "TOPUP": "WALLET_TOPUP",
    "REFUND": "PAYMENT_REFUND",
    "COMMISSION": "AGENT_COMMISSION",
}


def _money(value: Decimal) -> str:
    """Two-decimal text, matching the NUMERIC(18,2) ledger column."""
    return str(Decimal(value).quantize(Decimal("0.01")))


class WalletService:
    """Public interface of the Accounts & Wallet module.

    Other modules (payments, fees) must call only these methods.

    Every money-moving method accepts optional keyword arguments
    ``actor_id``, ``actor_type`` and ``reason_code``. They only change what is
    written to the audit log: without them the actor is the wallet's owner (or
    a system identity for PayLink's own wallets) and the reason is a default
    code for the kind of entry.
    """

    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    @staticmethod
    def _require_wallet(conn, wallet_id: UUID) -> None:
        existing = conn.execute(
            text("SELECT wallet_id FROM wallets WHERE wallet_id = :w"),
            {"w": wallet_id},
        ).scalar_one_or_none()
        if existing is None:
            raise WalletNotFound(f"wallet {wallet_id} not found")

    def get_balance(self, wallet_id: UUID) -> dict[str, Decimal]:
        """Return {'available': Decimal, 'held': Decimal}, computed from the ledger."""
        with self._engine.connect() as conn:
            self._require_wallet(conn, wallet_id)
            return self._balance(conn, wallet_id)

    def get_transactions(self, wallet_id: UUID) -> list[dict]:
        """Return the wallet's ledger entries, oldest first (transaction history)."""
        with self._engine.connect() as conn:
            self._require_wallet(conn, wallet_id)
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

    def hold(
        self,
        wallet_id: UUID,
        amount: Decimal,
        payment_ref: str,
        *,
        actor_id: UUID | None = None,
        actor_type: str | None = None,
        reason_code: str | None = None,
    ) -> None:
        """Move amount from available to held, atomically.

        Locks the wallet row first so concurrent holds are serialized.
        Raises WalletError for a non-positive amount or a missing or inactive
        wallet, and InsufficientFunds if available is less than amount.
        """
        if amount <= 0:
            raise WalletError("hold amount must be positive")
        self._check_actor(actor_id, actor_type)
        with self._engine.begin() as conn:
            # Lock the wallet row so concurrent holds run one after the other
            self._lock_active_wallet(conn, wallet_id)
            if self._balance(conn, wallet_id)["available"] < amount:
                raise InsufficientFunds(f"wallet {wallet_id} cannot hold {amount}")
            written = [
                self._insert_entry(
                    conn, wallet_id, "HOLD", balance_type, signed, payment_ref
                )
                for balance_type, signed in (("AVAILABLE", -amount), ("HELD", amount))
            ]
            self._audit_entries(
                conn, written, payment_ref, actor_id, actor_type, reason_code
            )

    def release_hold(
        self,
        payment_ref: str,
        *,
        actor_id: UUID | None = None,
        actor_type: str | None = None,
        reason_code: str | None = None,
    ) -> None:
        """Move the held amount back to available (failed payment)."""
        self._check_actor(actor_id, actor_type)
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
                raise WalletError(
                    f"Payment reference {payment_ref} belongs to multiple wallets"
                )

            wallet_id, held_amount = hold_rows[0]
            held_amount = Decimal(held_amount)

            if held_amount <= 0:
                raise WalletError(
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
                raise WalletError(f"Payment {payment_ref} has already been captured")

            # Reverse the original hold using two new ledger entries.
            written = [
                self._insert_entry(
                    conn, wallet_id, "RELEASE", balance_type, signed, payment_ref
                )
                for balance_type, signed in (
                    ("HELD", -held_amount),
                    ("AVAILABLE", held_amount),
                )
            ]
            self._audit_entries(
                conn, written, payment_ref, actor_id, actor_type, reason_code
            )

    def capture(
        self,
        payment_ref: str,
        biller_amount: Decimal,
        fee_amount: Decimal,
        *,
        actor_id: UUID | None = None,
        actor_type: str | None = None,
        reason_code: str | None = None,
    ) -> None:
        """Turn the hold into a final charge.

        Customer HELD -total, BILLER_SETTLEMENT AVAILABLE +biller_amount,
        FEE_INCOME AVAILABLE +fee_amount. Entries sum to zero.
        Raises WalletError unless biller_amount > 0 and fee_amount >= 0.
        """
        if biller_amount <= 0:
            raise WalletError("capture biller_amount must be positive")
        if fee_amount < 0:
            raise WalletError("capture fee_amount must not be negative")
        self._check_actor(actor_id, actor_type)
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
            written = [
                self._insert_entry(conn, w, entry_type, balance_type, amount, payment_ref)
                for w, entry_type, balance_type, amount in entries
            ]
            self._audit_entries(
                conn, written, payment_ref, actor_id, actor_type, reason_code
            )

    _CREDIT_REASONS = {"TOPUP", "REFUND", "COMMISSION"}

    def credit(
        self,
        wallet_id: UUID,
        amount: Decimal,
        reason: str,
        reference: str,
        *,
        actor_id: UUID | None = None,
        actor_type: str | None = None,
        reason_code: str | None = None,
    ) -> None:
        """Add money to available (top-up, refund, agent commission).

        Idempotent: the same (wallet, reason, reference) is applied once.
        Raises WalletError for a bad amount or reason, or a missing or
        inactive wallet.
        """
        if amount <= 0:
            raise WalletError("credit amount must be positive")
        if reason not in self._CREDIT_REASONS:
            raise WalletError(f"unknown credit reason {reason}")
        self._check_actor(actor_id, actor_type)
        with self._engine.begin() as conn:
            self._lock_active_wallet(conn, wallet_id)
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
            written = [
                self._insert_entry(
                    conn, wallet_id, reason, "AVAILABLE", amount, reference
                )
            ]
            self._audit_entries(
                conn, written, reference, actor_id, actor_type, reason_code
            )

    def top_up(
        self,
        wallet_id: UUID,
        amount: Decimal,
        source: str,
        reference: str,
        confirmed: bool = True,
        actor_id: UUID | None = None,
    ) -> None:
        """Fund a wallet by simulated CARD or confirmed AGENT_CASH, without a fee."""
        from pathlib import Path

        source = source.upper().strip() if isinstance(source, str) else ""
        if source not in {"CARD", "AGENT_CASH"}:
            raise WalletError("top-up source must be CARD or AGENT_CASH")
        if not confirmed:
            raise WalletError("top-up is not confirmed; no funds were credited")
        if not isinstance(reference, str) or not reference.strip():
            raise WalletError("top-up reference is required")
        try:
            value = Decimal(amount)
            config_path = Path(__file__).resolve().parent.parent / "config" / "limits.json"
            limits = json.loads(config_path.read_text(encoding="utf-8"))["top_up"]
            minimum, maximum = Decimal(limits["min"]), Decimal(limits["max"])
        except (KeyError, TypeError, ValueError, ArithmeticError) as exc:
            raise WalletError("invalid top-up amount or limits configuration") from exc
        if not value.is_finite() or value < minimum or value > maximum:
            raise WalletError(f"top-up amount must be between {minimum} and {maximum}")
        if value != value.quantize(Decimal("0.01")):
            raise WalletError("top-up amount must have at most two decimal places")

        if source == "AGENT_CASH" and actor_id is None:
            raise WalletError("AGENT_CASH top-up requires an agent confirmation")
        actor_type = None
        if actor_id is not None:
            with self._engine.connect() as conn:
                actor = conn.execute(
                    text("SELECT role, account_status FROM users WHERE user_id = :a"),
                    {"a": actor_id},
                ).first()
            if actor is None or actor.account_status != "ACTIVE":
                raise WalletError("top-up actor must be an active user")
            if source == "AGENT_CASH" and actor.role != "AGENT":
                raise WalletError("AGENT_CASH top-up must be confirmed by an AGENT")
            actor_type = actor.role
        self.credit(
            wallet_id, value, "TOPUP", reference.strip(), actor_id=actor_id,
            actor_type=actor_type, reason_code=f"WALLET_TOPUP_{source}",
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

    @staticmethod
    def _insert_entry(
        conn, wallet_id, entry_type, balance_type, amount, reference
    ) -> tuple:
        """Append one signed ledger entry; return what the audit row needs."""
        entry_id = conn.execute(
            text(
                "INSERT INTO ledger_entries (entry_id, wallet_id, entry_type, "
                "balance_type, amount, reference) "
                "VALUES (gen_random_uuid(), :w, :t, :b, :a, :r) "
                "RETURNING entry_id"
            ),
            {
                "w": wallet_id,
                "t": entry_type,
                "b": balance_type,
                "a": amount,
                "r": reference,
            },
        ).scalar_one()
        return entry_id, wallet_id, entry_type, balance_type, amount

    @staticmethod
    def _lock_wallet(conn, wallet_id: UUID) -> str | None:
        """Lock the wallet row until the transaction ends (serializes money moves).

        Returns the wallet status, or None if the wallet does not exist.
        """
        return conn.execute(
            text("SELECT status FROM wallets WHERE wallet_id = :w FOR UPDATE"),
            {"w": wallet_id},
        ).scalar_one_or_none()

    def _lock_active_wallet(self, conn, wallet_id: UUID) -> None:
        """Lock the wallet and require it to exist and be ACTIVE."""
        status = self._lock_wallet(conn, wallet_id)
        if status is None:
            raise WalletError(f"wallet {wallet_id} not found")
        if status != "ACTIVE":
            raise WalletError(f"wallet {wallet_id} is {status}, not ACTIVE")

    @staticmethod
    def _check_actor(actor_id: UUID | None, actor_type: str | None) -> None:
        """An actor id is meaningless without saying what kind of actor it is."""
        if actor_id is not None and actor_type is None:
            raise WalletError("actor_type is required when actor_id is given")

    @staticmethod
    def _resolve_actor(conn, wallet_id: UUID) -> tuple[UUID | None, str]:
        """Wallet owner as (user_id, role); PayLink's own wallets are SYSTEM."""
        row = conn.execute(
            text(
                "SELECT u.user_id, u.role FROM wallets w "
                "JOIN users u ON u.user_id = w.user_id WHERE w.wallet_id = :w"
            ),
            {"w": wallet_id},
        ).first()
        if row is None or row.role == "SYSTEM":
            return None, SYSTEM_ACTOR_TYPE
        return row.user_id, row.role

    def _audit_entries(
        self,
        conn,
        written: list[tuple],
        reference: str,
        actor_id: UUID | None,
        actor_type: str | None,
        reason_code: str | None,
    ) -> None:
        """Append one audit row per ledger entry, in the caller's transaction.

        This is what makes US-25 N4 / NFR-5 hold: no entry exists without its
        audit row. Balances in after_state are read once per wallet, after all
        of that wallet's entries for this operation are in.
        """
        balances: dict[UUID, dict[str, Decimal]] = {}
        actors: dict[UUID, tuple[UUID | None, str]] = {}
        for entry_id, wallet_id, entry_type, balance_type, amount in written:
            if wallet_id not in balances:
                balances[wallet_id] = self._balance(conn, wallet_id)
                actors[wallet_id] = (
                    (actor_id, actor_type)
                    if actor_type is not None
                    else self._resolve_actor(conn, wallet_id)
                )
            who_id, who_type = actors[wallet_id]
            if wallet_id == BILLER_SETTLEMENT_WALLET_ID and entry_type == "CAPTURE":
                default_reason = "BILLER_SETTLEMENT"
            else:
                default_reason = _DEFAULT_REASONS[entry_type]
            after_state = {
                "wallet_id": str(wallet_id),
                "reference": reference,
                "entry_type": entry_type,
                "balance_type": balance_type,
                "amount": _money(amount),
                "available": _money(balances[wallet_id]["available"]),
                "held": _money(balances[wallet_id]["held"]),
            }
            conn.execute(
                text(
                    "INSERT INTO audit_logs (audit_id, actor_id, actor_type, "
                    "action, entity_type, entity_id, reason, after_state) "
                    "VALUES (gen_random_uuid(), :a, :t, :c, 'LEDGER_ENTRY', :e, "
                    ":r, CAST(:s AS JSONB))"
                ),
                {
                    "a": who_id,
                    "t": who_type,
                    "c": entry_type,
                    "e": entry_id,
                    "r": reason_code or default_reason,
                    "s": json.dumps(after_state),
                },
            )