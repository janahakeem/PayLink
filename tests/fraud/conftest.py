import os
import uuid
from decimal import Decimal

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, text

TEST_DB_URL = os.getenv(
    "TEST_DATABASE_URL",
    "postgresql+psycopg://paylink:paylink_dev@localhost:5432/paylink_test",
)


@pytest.fixture(scope="session")
def engine():
    config = Config("alembic.ini")
    config.set_main_option("sqlalchemy.url", TEST_DB_URL)
    command.upgrade(config, "head")
    database_engine = create_engine(TEST_DB_URL)
    yield database_engine
    database_engine.dispose()


@pytest.fixture
def clean_fraud_tables(engine):
    """Remove test payments before their referenced wallets and users."""
    yield
    with engine.begin() as conn:
        conn.execute(
            text(
                "TRUNCATE payment_state_history, refund_requests, notifications, biller_callbacks, payments, ledger_entries, audit_logs, account_blocks"
            )
        )
        conn.execute(
            text(
                "DELETE FROM wallets WHERE user_id NOT IN "
                "(SELECT user_id FROM users WHERE role = 'SYSTEM')"
            )
        )
        conn.execute(text("DELETE FROM users WHERE role <> 'SYSTEM'"))


@pytest.fixture
def make_user_wallet(engine):
    def _make(
        *,
        role: str = "CUSTOMER",
        level: str = "BASIC",
        status: str = "ACTIVE",
    ):
        user_id, wallet_id = uuid.uuid4(), uuid.uuid4()
        tag = uuid.uuid4().hex[:20]
        with engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO users (user_id, full_name, phone_number, national_id, "
                    "password_hash, role, verification_level, account_status) "
                    "VALUES (:user_id, 'Fraud Test', :phone, :national_id, 'x', "
                    ":role, :level, :status)"
                ),
                {
                    "user_id": user_id,
                    "phone": tag,
                    "national_id": tag,
                    "role": role,
                    "level": level,
                    "status": status,
                },
            )
            conn.execute(
                text(
                    "INSERT INTO wallets (wallet_id, user_id, currency, status) "
                    "VALUES (:wallet_id, :user_id, 'EGP', 'ACTIVE')"
                ),
                {"wallet_id": wallet_id, "user_id": user_id},
            )
        return user_id, wallet_id

    return _make


@pytest.fixture
def insert_payment(engine):
    def _insert(
        *,
        wallet_id,
        created_at,
        amount=Decimal("10.00"),
        service_fee=Decimal("0.00"),
        status="INITIATED",
        agent_id=None,
        payment_id=None,
    ):
        payment_id = payment_id or uuid.uuid4()
        unknown_since = created_at if status == "UNKNOWN" else None
        with engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO payments "
                    "(payment_id, wallet_id, service_id, agent_id, idempotency_key, "
                    "bill_reference, amount, service_fee, total_amount, status, "
                    "retry_count, unknown_since, created_at, updated_at) "
                    "VALUES (:payment_id, :wallet_id, NULL, :agent_id, :key, "
                    "'BILL-REF', :amount, :fee, :total, :status, 0, "
                    ":unknown_since, :created_at, :created_at)"
                ),
                {
                    "payment_id": payment_id,
                    "wallet_id": wallet_id,
                    "agent_id": agent_id,
                    "key": str(payment_id),
                    "amount": amount,
                    "fee": service_fee,
                    "total": amount + service_fee,
                    "status": status,
                    "unknown_since": unknown_since,
                    "created_at": created_at,
                },
            )
        return payment_id

    return _insert