"""US-25 N1/N4/E1 and NFR-5: every ledger entry has its own audit record."""
import uuid
from decimal import Decimal

import pytest
from sqlalchemy import text

from app.common.errors import WalletError
from app.common.system_accounts import (
    BILLER_SETTLEMENT_WALLET_ID,
    FEE_INCOME_WALLET_ID,
)

# The NFR-5 query from the requirements: ledger entries with NO audit row.
MISSING_AUDIT_SQL = text(
    "SELECT l.entry_id FROM ledger_entries l "
    "LEFT JOIN audit_logs a ON a.entity_type = 'LEDGER_ENTRY' "
    "AND a.entity_id = l.entry_id WHERE a.audit_id IS NULL"
)


def _missing_audit(engine):
    with engine.connect() as conn:
        return conn.execute(MISSING_AUDIT_SQL).all()


def _entries(engine, reference, wallet_id=None):
    """Ledger entries of one reference joined to their audit rows."""
    sql = (
        "SELECT l.wallet_id, l.entry_type, l.balance_type, l.amount, "
        "a.action, a.actor_id, a.actor_type, a.reason, a.after_state "
        "FROM ledger_entries l JOIN audit_logs a "
        "ON a.entity_type = 'LEDGER_ENTRY' AND a.entity_id = l.entry_id "
        "WHERE l.reference = :r"
    )
    params = {"r": reference}
    if wallet_id is not None:
        sql += " AND l.wallet_id = :w"
        params["w"] = wallet_id
    with engine.connect() as conn:
        return conn.execute(text(sql), params).all()


def _user_id(engine, wallet_id):
    with engine.connect() as conn:
        return conn.execute(
            text("SELECT user_id FROM wallets WHERE wallet_id = :w"),
            {"w": wallet_id},
        ).scalar_one()


def test_planted_ledger_row_is_caught_by_the_query(make_wallet, engine):
    """NFR-5: first prove the query can fail, then trust its empty result."""
    # make_wallet seeds its balance straight into the ledger: no audit row
    make_wallet(available=Decimal("10.00"))
    assert len(_missing_audit(engine)) == 1


def test_credit_audits_the_entry_with_owner_and_reason(
    wallet_service, make_wallet, engine
):
    wallet_id = make_wallet()
    wallet_service.credit(wallet_id, Decimal("100.00"), "TOPUP", "TOPUP-1")
    (row,) = _entries(engine, "TOPUP-1")
    assert row.action == "TOPUP"
    assert row.reason == "WALLET_TOPUP"
    assert row.actor_id == _user_id(engine, wallet_id)
    assert row.actor_type == "CUSTOMER"
    assert row.after_state == {
        "wallet_id": str(wallet_id),
        "reference": "TOPUP-1",
        "entry_type": "TOPUP",
        "balance_type": "AVAILABLE",
        "amount": "100.00",
        "available": "100.00",
        "held": "0.00",
    }
    assert _missing_audit(engine) == []


@pytest.mark.parametrize(
    ("reason", "expected"),
    [
        ("REFUND", "PAYMENT_REFUND"),
        ("COMMISSION", "AGENT_COMMISSION"),
    ],
)
def test_credit_reason_codes_and_agent_actor(
    wallet_service, make_wallet, engine, reason, expected
):
    wallet_id = make_wallet(role="AGENT")
    wallet_service.credit(wallet_id, Decimal("1.00"), reason, "REF-1")
    (row,) = _entries(engine, "REF-1")
    assert row.reason == expected
    assert row.actor_type == "AGENT"
    assert _missing_audit(engine) == []


def test_hold_audits_both_entries(wallet_service, make_wallet, engine):
    wallet_id = make_wallet(available=Decimal("500.00"))
    wallet_service.hold(wallet_id, Decimal("100.00"), "PAY-1")
    rows = _entries(engine, "PAY-1")
    assert sorted(r.balance_type for r in rows) == ["AVAILABLE", "HELD"]
    assert {r.reason for r in rows} == {"PAYMENT_HOLD"}
    assert {r.action for r in rows} == {"HOLD"}
    assert all(r.after_state["available"] == "400.00" for r in rows)
    assert all(r.after_state["held"] == "100.00" for r in rows)


def test_release_audits_its_entries(wallet_service, make_wallet, engine):
    wallet_id = make_wallet(available=Decimal("500.00"))
    wallet_service.hold(wallet_id, Decimal("100.00"), "PAY-1")
    wallet_service.release_hold("PAY-1")
    release = [r for r in _entries(engine, "PAY-1") if r.action == "RELEASE"]
    assert len(release) == 2
    assert {r.reason for r in release} == {"PAYMENT_RELEASE"}


def test_capture_audits_customer_and_system_wallet_entries(
    wallet_service, make_wallet, engine
):
    wallet_id = make_wallet(available=Decimal("500.00"))
    wallet_service.hold(wallet_id, Decimal("102.50"), "PAY-1")
    wallet_service.capture("PAY-1", Decimal("100.00"), Decimal("2.50"))

    (customer,) = [
        r for r in _entries(engine, "PAY-1", wallet_id) if r.action == "CAPTURE"
    ]
    assert customer.reason == "PAYMENT_CAPTURE"
    assert customer.actor_type == "CUSTOMER"

    (settlement,) = _entries(engine, "PAY-1", BILLER_SETTLEMENT_WALLET_ID)
    assert settlement.reason == "BILLER_SETTLEMENT"
    assert settlement.actor_id is None
    assert settlement.actor_type == "SYSTEM:PaymentSettlement"
    assert settlement.after_state["entry_type"] == "CAPTURE"

    (fee,) = _entries(engine, "PAY-1", FEE_INCOME_WALLET_ID)
    assert fee.reason == "SERVICE_FEE"
    assert fee.actor_id is None
    assert fee.actor_type == "SYSTEM:PaymentSettlement"
    assert fee.after_state["entry_type"] == "FEE"


def test_no_ledger_entry_lacks_an_audit_record(wallet_service, make_wallet, engine):
    """US-25 N4 / NFR-5: 100% coverage after every kind of money movement."""
    topup = make_wallet()
    wallet_service.credit(topup, Decimal("100.00"), "TOPUP", "TOPUP-1")
    paid, failed = make_wallet(), make_wallet()
    for w in (paid, failed):
        wallet_service.credit(w, Decimal("300.00"), "TOPUP", f"T-{w}")
    wallet_service.hold(paid, Decimal("102.50"), "PAY-OK")
    wallet_service.hold(failed, Decimal("102.50"), "PAY-BAD")
    wallet_service.capture("PAY-OK", Decimal("100.00"), Decimal("2.50"))
    wallet_service.release_hold("PAY-BAD")
    wallet_service.credit(paid, Decimal("1.00"), "COMMISSION", "COMM-1")
    wallet_service.credit(paid, Decimal("50.00"), "REFUND", "REF-1")
    with engine.connect() as conn:
        ledger = conn.execute(text("SELECT count(*) FROM ledger_entries")).scalar_one()
        audited = conn.execute(
            text("SELECT count(*) FROM audit_logs WHERE entity_type = 'LEDGER_ENTRY'")
        ).scalar_one()
    # one audit row per ledger entry, customer wallets and system wallets alike
    assert audited == ledger
    assert _missing_audit(engine) == []


def test_zero_fee_capture_is_fully_audited(wallet_service, make_wallet, engine):
    wallet_id = make_wallet()
    wallet_service.credit(wallet_id, Decimal("500.00"), "TOPUP", "TOPUP-1")
    wallet_service.hold(wallet_id, Decimal("100.00"), "PAY-1")
    wallet_service.capture("PAY-1", Decimal("100.00"), Decimal("0.00"))
    assert _entries(engine, "PAY-1", FEE_INCOME_WALLET_ID) == []
    assert _missing_audit(engine) == []


def test_repeated_credit_writes_one_audit_record(wallet_service, make_wallet, engine):
    wallet_id = make_wallet()
    wallet_service.credit(wallet_id, Decimal("100.00"), "TOPUP", "TOPUP-1")
    wallet_service.credit(wallet_id, Decimal("100.00"), "TOPUP", "TOPUP-1")
    assert len(_entries(engine, "TOPUP-1")) == 1


def test_caller_supplied_actor_and_reason_code_are_recorded(
    wallet_service, make_wallet, engine
):
    wallet_id = make_wallet(available=Decimal("500.00"))
    support = make_wallet(role="SUPPORT")
    support_id = _user_id(engine, support)
    wallet_service.credit(
        wallet_id,
        Decimal("20.00"),
        "REFUND",
        "REF-9",
        actor_id=support_id,
        actor_type="SUPPORT",
        reason_code="SUPPORT_APPROVED_REFUND",
    )
    (row,) = _entries(engine, "REF-9")
    assert row.actor_id == support_id
    assert row.actor_type == "SUPPORT"
    assert row.reason == "SUPPORT_APPROVED_REFUND"


def test_system_actor_can_be_supplied_without_an_id(
    wallet_service, make_wallet, engine
):
    wallet_id = make_wallet(available=Decimal("200.00"))
    wallet_service.hold(wallet_id, Decimal("102.50"), "PAY-1")
    wallet_service.capture(
        "PAY-1",
        Decimal("100.00"),
        Decimal("2.50"),
        actor_type="SYSTEM:BillerCallback:TopUpNet",
        reason_code="BILLER_CONFIRMED",
    )
    captured = [r for r in _entries(engine, "PAY-1") if r.action in ("CAPTURE", "FEE")]
    assert len(captured) == 3
    assert {r.actor_type for r in captured} == {"SYSTEM:BillerCallback:TopUpNet"}
    assert {r.actor_id for r in captured} == {None}
    assert {r.reason for r in captured} == {"BILLER_CONFIRMED"}


def test_actor_id_without_actor_type_is_rejected(wallet_service, make_wallet):
    wallet_id = make_wallet()
    with pytest.raises(WalletError):
        wallet_service.credit(
            wallet_id, Decimal("1.00"), "TOPUP", "T-1", actor_id=uuid.uuid4()
        )