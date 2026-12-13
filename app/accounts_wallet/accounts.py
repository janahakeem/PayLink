import hashlib
import json
import os
import uuid

from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import IntegrityError

from app.common.errors import WalletError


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
                conn.execute(
                    text(
                        "INSERT INTO audit_logs (audit_id, actor_id, actor_type, action, "
                        "entity_type, entity_id, reason, after_state) "
                        "VALUES (gen_random_uuid(), :u, 'USER', 'REGISTER', 'USER', :u, "
                        "'customer registration', CAST(:s AS JSONB))"
                    ),
                    {"u": user_id, "s": json.dumps({"verification_level": "BASIC"})},
                )
        except IntegrityError as exc:
            raise WalletError("phone number or national id already registered") from exc
        return user_id, wallet_id

    @staticmethod
    def _hash_password(password: str) -> str:
        salt = os.urandom(16)
        digest = hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1)
        return f"scrypt${salt.hex()}${digest.hex()}"