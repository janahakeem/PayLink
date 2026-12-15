import hashlib
import json
import os
import uuid
from decimal import Decimal
from pathlib import Path

from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError

from app.common.errors import WalletError


# From app/accounts_wallet/domain/accounts.py -> .parent is domain/, .parent.parent is accounts_wallet/
LIMITS_PATH = Path(__file__).resolve().parent.parent / "config" / "limits.json"


class AccountService:
    """Customers, wallets and verification levels."""

    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def register_customer(
        self, full_name: str, phone: str, national_id: str, password: str
    ) -> tuple[uuid.UUID, uuid.UUID]:
        """Create a BASIC customer and its wallet atomically. Returns (user_id, wallet_id)."""
        user_id, wallet_id = uuid.uuid4(), uuid.uuid4()
        try:
            with self._engine.begin() as conn:
                conn.execute(
                    text(
                        "INSERT INTO users (user_id, full_name, phone_number, national_id, "
                        "password_hash, role, verification_level, account_status) "
                        "VALUES (:u, :n, :p, :i, :h, 'CUSTOMER', 'BASIC', 'ACTIVE')"
                    ),
                    {
                        "u": user_id,
                        "n": full_name,
                        "p": phone,
                        "i": national_id,
                        "h": self._hash_password(password),
                    },
                )
                conn.execute(
                    text(
                        "INSERT INTO wallets (wallet_id, user_id, currency, status) "
                        "VALUES (:w, :u, 'EGP', 'ACTIVE')"
                    ),
                    {"w": wallet_id, "u": user_id},
                )
                self._audit_user(
                    conn,
                    user_id,
                    user_id,
                    "USER",
                    "REGISTER",
                    "customer registration",
                    None,
                    {"verification_level": "BASIC"},
                )
        except IntegrityError as exc:
            raise WalletError("phone number or national id already registered") from exc
        return user_id, wallet_id

    def upgrade_to_verified(self, user_id: uuid.UUID, actor_id: uuid.UUID) -> None:
        """Raise the user's verification level to VERIFIED and audit it, atomically."""
        with self._engine.begin() as conn:
            row = conn.execute(
                text(
                    "SELECT verification_level FROM users "
                    "WHERE user_id = :u FOR UPDATE"
                ),
                {"u": user_id},
            ).first()
            if row is None:
                raise WalletError(f"user {user_id} not found")
            if row[0] == "VERIFIED":
                return  # already verified: idempotent, no second audit record
            conn.execute(
                text(
                    "UPDATE users SET verification_level = 'VERIFIED' "
                    "WHERE user_id = :u"
                ),
                {"u": user_id},
            )
            self._audit_user(
                conn,
                user_id,
                actor_id,
                "ADMIN",
                "UPGRADE_TO_VERIFIED",
                "verification upgrade",
                {"verification_level": row[0]},
                {"verification_level": "VERIFIED"},
            )

    @staticmethod
    def daily_limit_for(level: str) -> Decimal:
        """Daily payment limit for a verification level, read from config/limits.json."""
        limits = json.loads(LIMITS_PATH.read_text(encoding="utf-8"))["daily_limit"]
        if level not in limits:
            raise WalletError(f"unknown verification level {level}")
        return Decimal(limits[level])

    @staticmethod
    def _hash_password(password: str) -> str:
        salt = os.urandom(16)
        digest = hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1)
        return f"scrypt${salt.hex()}${digest.hex()}"

    @staticmethod
    def _audit_user(
        conn,
        user_id: uuid.UUID,
        actor_id: uuid.UUID,
        actor_type: str,
        action: str,
        reason: str,
        before_state: dict | None,
        after_state: dict,
    ) -> None:
        """Append an audit record about a user, in the caller's transaction."""
        conn.execute(
            text(
                "INSERT INTO audit_logs (audit_id, actor_id, actor_type, action, "
                "entity_type, entity_id, reason, before_state, after_state) "
                "VALUES (gen_random_uuid(), :a, :t, :c, 'USER', :u, :r, "
                "CAST(:b AS JSONB), CAST(:s AS JSONB))"
            ),
            {
                "a": actor_id,
                "t": actor_type,
                "c": action,
                "u": user_id,
                "r": reason,
                "b": json.dumps(before_state) if before_state is not None else None,
                "s": json.dumps(after_state),
            },
        )