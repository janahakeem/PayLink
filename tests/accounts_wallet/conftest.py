import os
import uuid
from decimal import Decimal

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, text

from app.accounts_wallet.domain.service import WalletService

TEST_DB_URL = os.getenv(
    "TEST_DATABASE_URL",
    "postgresql+psycopg://paylink:paylink_dev@localhost:5432/paylink_test",
)


@pytest.fixture(scope="session")
def engine():
    """Create the schema once per test run, using the real migrations."""
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", TEST_DB_URL)
    command.upgrade(cfg, "head")
    eng = create_engine(TEST_DB_URL)
    yield eng
    eng.dispose()


@pytest.fixture(autouse=True)
def clean_db(engine):
    """After each test: empty the money tables, keep the SYSTEM accounts."""
    yield
    with engine.begin() as conn:
        # TRUNCATE is allowed; the append-only trigger only blocks UPDATE/DELETE
        conn.execute(text("TRUNCATE ledger_entries, audit_logs, account_blocks"))
        conn.execute(
            text(
                "DELETE FROM wallets WHERE user_id NOT IN "
                "(SELECT user_id FROM users WHERE role = 'SYSTEM')"
            )
        )
        conn.execute(text("DELETE FROM users WHERE role <> 'SYSTEM'"))


@pytest.fixture
def wallet_service(engine):
    return WalletService(engine)


@pytest.fixture
def make_wallet(engine):
    """Create a user (CUSTOMER by default) + wallet, optionally pre-funded."""

    def _make(available: Decimal = Decimal("0.00"), role: str = "CUSTOMER"):
        user_id, wallet_id = uuid.uuid4(), uuid.uuid4()
        tag = uuid.uuid4().hex[:20]
        with engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO users (user_id, full_name, phone_number, national_id, "
                    "password_hash, role, verification_level, account_status) "
                    "VALUES (:u, 'Test User', :t, :t, 'x', :role, 'BASIC', 'ACTIVE')"
                ),
                {"u": user_id, "t": tag, "role": role},
            )
            conn.execute(
                text(
                    "INSERT INTO wallets (wallet_id, user_id, currency, status) "
                    "VALUES (:w, :u, 'EGP', 'ACTIVE')"
                ),
                {"w": wallet_id, "u": user_id},
            )
            if available:
                conn.execute(
                    text(
                        "INSERT INTO ledger_entries (entry_id, wallet_id, entry_type, "
                        "balance_type, amount, reference) "
                        "VALUES (gen_random_uuid(), :w, 'TOPUP', 'AVAILABLE', :a, :r)"
                    ),
                    {"w": wallet_id, "a": available, "r": f"SEED-{wallet_id}"},
                )
        return wallet_id

    return _make