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
        self,
        full_name: str,
        phone: str,
        national_id: str,
        password: str,
        role: str = "CUSTOMER",
    ) -> tuple[uuid.UUID, uuid.UUID]:
        """Create a BASIC customer or agent and its wallet atomically."""
        role = role.upper().strip() if isinstance(role, str) else ""
        if role not in {"CUSTOMER", "AGENT"}:
            raise WalletError("registration role must be CUSTOMER or AGENT")
        fields = {
            "full name": (full_name, 100),
            "phone": (phone, 20),
            "national id": (national_id, 20),
            "password": (password, None),
        }
        for label, (value, maximum) in fields.items():
            if not isinstance(value, str) or not value.strip():
                raise WalletError(f"{label} is required")
            if maximum is not None and len(value) > maximum:
                raise WalletError(f"{label} must be at most {maximum} characters")

        user_id, wallet_id = uuid.uuid4(), uuid.uuid4()
        try:
            with self._engine.begin() as conn:
                conn.execute(
                    text(
                        "INSERT INTO users (user_id, full_name, phone_number, national_id, "
                        "password_hash, role, verification_level, account_status) "
                        "VALUES (:u, :n, :p, :i, :h, :role, 'BASIC', 'ACTIVE')"
                    ),
                    {
                        "u": user_id,
                        "n": full_name.strip(),
                        "p": phone.strip(),
                        "i": national_id.strip(),
                        "h": self._hash_password(password),
                        "role": role,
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
                    role,
                    "REGISTER",
                    f"{role.lower()} registration",
                    None,
                    {"role": role, "verification_level": "BASIC"},
                )
        except IntegrityError as exc:
            raise WalletError("phone number or national id already registered") from exc
        return user_id, wallet_id

    def register_agent(
        self, full_name: str, phone: str, national_id: str, password: str
    ) -> tuple[uuid.UUID, uuid.UUID]:
        """Convenience wrapper for registering an agent."""
        return self.register_customer(full_name, phone, national_id, password, role="AGENT")

    def upgrade_to_verified(self, user_id: uuid.UUID, actor_id: uuid.UUID) -> None:
        """Verify a user after an active ADMIN or SUPPORT employee approves it."""
        with self._engine.begin() as conn:
            actor = self._authorized_actor(conn, actor_id)
            row = conn.execute(
                text("SELECT verification_level FROM users WHERE user_id = :u FOR UPDATE"),
                {"u": user_id},
            ).first()
            if row is None:
                raise WalletError(f"user {user_id} not found")
            if row[0] == "VERIFIED":
                return
            conn.execute(
                text("UPDATE users SET verification_level = 'VERIFIED' WHERE user_id = :u"),
                {"u": user_id},
            )
            self._audit_user(
                conn, user_id, actor_id, actor.role, "UPGRADE_TO_VERIFIED",
                "verification upgrade", {"verification_level": row[0]},
                {"verification_level": "VERIFIED"},
            )

    def block_account(self, user_id: uuid.UUID, actor_id: uuid.UUID, reason: str) -> None:
        """Apply a permanent MANUAL block and record the administrative action."""
        self._require_reason(reason)
        with self._engine.begin() as conn:
            actor = self._authorized_actor(conn, actor_id)
            user = conn.execute(
                text("SELECT account_status FROM users WHERE user_id = :u FOR UPDATE"),
                {"u": user_id},
            ).first()
            if user is None:
                raise WalletError(f"user {user_id} not found")
            existing = conn.execute(
                text("SELECT block_id FROM account_blocks WHERE user_id = :u "
                     "AND block_type = 'MANUAL' AND lifted_at IS NULL"),
                {"u": user_id},
            ).first()
            if existing is None:
                conn.execute(
                    text("INSERT INTO account_blocks (block_id, user_id, reason, "
                         "blocked_until, created_by, block_type) VALUES "
                         "(gen_random_uuid(), :u, :r, NULL, :a, 'MANUAL')"),
                    {"u": user_id, "r": reason.strip(), "a": actor_id},
                )
            conn.execute(text("UPDATE users SET account_status = 'BLOCKED' WHERE user_id = :u"),
                         {"u": user_id})
            self._audit_user(conn, user_id, actor_id, actor.role, "ACCOUNT_BLOCKED",
                             reason.strip(), {"account_status": user.account_status},
                             {"account_status": "BLOCKED", "block_type": "MANUAL"})

    def unblock_account(
        self, user_id: uuid.UUID, actor_id: uuid.UUID, reason: str, now=None
    ) -> None:
        """Lift a manual block; velocity blocks remain until their expiry."""
        from datetime import datetime
        from app.common.domain.clock import CAIRO_TZ, require_aware

        self._require_reason(reason)
        current = now or datetime.now(CAIRO_TZ)
        require_aware(current)
        with self._engine.begin() as conn:
            actor = self._authorized_actor(conn, actor_id)
            user = conn.execute(
                text("SELECT account_status FROM users WHERE user_id = :u FOR UPDATE"),
                {"u": user_id},
            ).first()
            if user is None:
                raise WalletError(f"user {user_id} not found")
            manual = conn.execute(
                text("SELECT block_id FROM account_blocks WHERE user_id = :u "
                     "AND block_type = 'MANUAL' AND lifted_at IS NULL FOR UPDATE"),
                {"u": user_id},
            ).first()
            if manual is None:
                velocity = conn.execute(
                    text("SELECT blocked_until FROM account_blocks WHERE user_id = :u "
                         "AND block_type = 'VELOCITY' AND lifted_at IS NULL "
                         "AND blocked_until > :now ORDER BY blocked_until DESC LIMIT 1"),
                    {"u": user_id, "now": current},
                ).first()
                if velocity is not None:
                    raise WalletError(f"account has an active VELOCITY block until {velocity[0]}")
                if user.account_status == "BLOCKED":
                    conn.execute(text("UPDATE users SET account_status = 'ACTIVE' WHERE user_id = :u"),
                                 {"u": user_id})
                    self._audit_user(conn, user_id, actor_id, actor.role,
                                     "VELOCITY_BLOCK_EXPIRED", reason.strip(),
                                     {"account_status": "BLOCKED"},
                                     {"account_status": "ACTIVE"})
                    return
                raise WalletError("no active MANUAL block to unblock")

            conn.execute(
                text("UPDATE account_blocks SET lifted_at = :now WHERE block_id = :b"),
                {"now": current, "b": manual.block_id},
            )
            active = conn.execute(
                text("SELECT 1 FROM account_blocks WHERE user_id = :u AND lifted_at IS NULL "
                     "AND (block_type = 'MANUAL' OR "
                     "(block_type = 'VELOCITY' AND blocked_until > :now)) LIMIT 1"),
                {"u": user_id, "now": current},
            ).first()
            new_status = "BLOCKED" if active else "ACTIVE"
            conn.execute(text("UPDATE users SET account_status = :s WHERE user_id = :u"),
                         {"s": new_status, "u": user_id})
            self._audit_user(conn, user_id, actor_id, actor.role, "ACCOUNT_UNBLOCKED",
                             reason.strip(), {"account_status": user.account_status},
                             {"account_status": new_status, "manual_block_lifted": True})

    @staticmethod
    def _require_reason(reason: str) -> None:
        if not isinstance(reason, str) or not reason.strip():
            raise WalletError("reason is required")
        if len(reason.strip()) > 255:
            raise WalletError("reason must be at most 255 characters")

    @staticmethod
    def _authorized_actor(conn, actor_id: uuid.UUID):
        actor = conn.execute(
            text("SELECT role, account_status FROM users WHERE user_id = :a"),
            {"a": actor_id},
        ).first()
        if actor is None or actor.account_status != "ACTIVE" or actor.role not in {"ADMIN", "SUPPORT"}:
            raise WalletError("actor must be an active ADMIN or SUPPORT user")
        return actor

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