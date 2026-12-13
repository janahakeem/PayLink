"""Ledger (US-05 / FR-5) and audit log (US-25 E2) rows cannot be changed."""
import uuid
from datetime import UTC, datetime
from decimal import Decimal

import pytest
from sqlalchemy import MetaData, Table, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app.accounts_wallet.models import LedgerEntry, User, Wallet

SYSTEM_ACTOR = "SYSTEM:BillerCallback:TopUpNet"  # 30 characters

# A value for each Python type a required column may have.
SAMPLES = {
    str: lambda: "x",
    int: lambda: 1,
    uuid.UUID: uuid.uuid4,
    datetime: lambda: datetime.now(UTC),
    Decimal: lambda: Decimal("1.00"),
    dict: dict,
}


def insert_audit_row(engine):
    """Insert one audit row, reading the column list from the database."""
    table = Table("audit_logs", MetaData(), autoload_with=engine)
    # Only columns the database cannot fill itself.
    values = {
        c.name: SAMPLES[c.type.python_type]()
        for c in table.columns
        if not c.nullable and c.server_default is None
    }
    values["actor_type"] = SYSTEM_ACTOR
    with engine.begin() as conn:
        conn.execute(table.insert().values(values))


@pytest.fixture
def ledger_row(clean_db, engine):
    """One user, one wallet and one ledger entry, built from the real models."""
    unique = uuid.uuid4().hex[:12]  # phone and national ID must be unique
    with Session(engine) as session, session.begin():
        user = User(
            full_name="Append Only",
            phone_number=unique,
            national_id=unique,
            password_hash="not-a-real-hash",
            role="CUSTOMER",
        )
        session.add(user)
        session.flush()  # sends the INSERT so user_id exists
        wallet = Wallet(user_id=user.user_id)
        session.add(wallet)
        session.flush()
        session.add(
            LedgerEntry(
                wallet_id=wallet.wallet_id,
                entry_type="TOPUP",
                balance_type="AVAILABLE",
                amount=Decimal("100.00"),
                reference=f"append-only-{unique}",
            )
        )


@pytest.fixture
def audit_row(clean_db, engine):
    insert_audit_row(engine)


def assert_rejected(engine, statement, message):
    with pytest.raises(DBAPIError, match=message), engine.begin() as conn:
        conn.execute(text(statement))


def count(engine, table):
    with engine.connect() as conn:
        return conn.execute(text(f"SELECT count(*) FROM {table}")).scalar_one()


@pytest.mark.parametrize(
    "statement",
    ["UPDATE ledger_entries SET amount = amount + 1", "DELETE FROM ledger_entries"],
)
def test_ledger_is_append_only(engine, ledger_row, statement):
    # A row trigger never fires on an empty table, so prove there is a row.
    assert count(engine, "ledger_entries") > 0
    assert_rejected(engine, statement, "append-only")


@pytest.mark.parametrize(
    "statement",
    ["UPDATE audit_logs SET actor_type = 'HACKER'", "DELETE FROM audit_logs"],
)
def test_audit_log_is_append_only(engine, audit_row, statement):
    assert count(engine, "audit_logs") > 0
    assert_rejected(engine, statement, "audit_logs is append-only")


def test_audit_actor_holds_system_identity(engine, audit_row):
    with engine.connect() as conn:
        actor = conn.execute(text("SELECT actor_type FROM audit_logs")).scalar_one()
    assert actor == SYSTEM_ACTOR