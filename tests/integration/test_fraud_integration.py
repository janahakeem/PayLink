from datetime import datetime, timedelta
from decimal import Decimal
import uuid
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import text

from app.accounts_wallet.domain.service import WalletService
from app.fraud.domain.service import SqlFraudCheckService
from app.payments.domain.idempotency import PaymentService
from app.payments.domain.lifecycle import PaymentStatus
from app.payments.domain.ports import BillerOutcome, PaymentRequest
from app.payments.store import SqlIdempotencyStore

pytestmark = pytest.mark.usefixtures("clean_payments")

CAIRO = ZoneInfo("Africa/Cairo")


class RecordingBiller:
    def __init__(self, outcome: BillerOutcome = BillerOutcome.CONFIRMED) -> None:
        self.outcome = outcome
        self.calls: list[tuple] = []

    def send(self, payment_ref, bill_reference, amount) -> BillerOutcome:
        self.calls.append((payment_ref, bill_reference, amount))
        return self.outcome


def _build_payment_service(engine, biller, clock_holder):
    return PaymentService(
        store=SqlIdempotencyStore(lambda: _session_for(engine)),
        wallet=WalletService(engine),
        biller=biller,
        clock=lambda: clock_holder["now"],
        fraud_checker=SqlFraudCheckService(engine),
    )


def _session_for(engine):
    from sqlalchemy.orm import sessionmaker

    return sessionmaker(bind=engine, expire_on_commit=False)()


def _create_user_and_wallet(
    engine,
    *,
    role: str = "CUSTOMER",
    level: str = "VERIFIED",
    status: str = "ACTIVE",
    opening_balance: Decimal = Decimal("50000.00"),
):
    user_id = uuid.uuid4()
    wallet_id = uuid.uuid4()
    tag = uuid.uuid4().hex[:18]
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO users (user_id, full_name, phone_number, national_id, "
                "password_hash, role, verification_level, account_status) "
                "VALUES (:uid, 'Integration User', :phone, :nid, 'hash', "
                ":role, :level, :status)"
            ),
            {
                "uid": user_id,
                "phone": tag,
                "nid": tag,
                "role": role,
                "level": level,
                "status": status,
            },
        )
        conn.execute(
            text(
                "INSERT INTO wallets (wallet_id, user_id, currency, status) "
                "VALUES (:wid, :uid, 'EGP', 'ACTIVE')"
            ),
            {"wid": wallet_id, "uid": user_id},
        )
    if opening_balance > Decimal("0.00"):
        WalletService(engine).credit(
            wallet_id,
            opening_balance,
            reason="TOPUP",
            reference=f"topup-{uuid.uuid4()}",
        )
    return user_id, wallet_id


@pytest.mark.parametrize("bad_amount", [Decimal("4.99"), Decimal("10000.01")])
def test_out_of_range_amount_rejected_before_hold_and_biller(engine, bad_amount):
    _, wallet_id = _create_user_and_wallet(engine)
    biller = RecordingBiller()
    clock = {"now": datetime(2026, 12, 15, 14, 0, tzinfo=CAIRO)}
    svc = _build_payment_service(engine, biller, clock)

    result = svc.submit(
        PaymentRequest(
            wallet_id=wallet_id,
            bill_reference="BILL-100",
            amount=bad_amount,
            fee=Decimal("5.00"),
            idempotency_key=f"idem-{uuid.uuid4()}",
        )
    )

    assert result.status is PaymentStatus.REJECTED
    assert len(biller.calls) == 0
    with engine.begin() as conn:
        hold_or_charge_count = conn.execute(
            text(
                "SELECT COUNT(*) FROM ledger_entries "
                "WHERE wallet_id = :wid AND entry_type <> 'TOPUP'"
            ),
            {"wid": wallet_id},
        ).scalar_one()
    assert hold_or_charge_count == 0
    assert WalletService(engine).get_balance(wallet_id) == {
        "available": Decimal("50000.00"),
        "held": Decimal("0.00"),
    }


def test_daily_limit_checks_bill_amount_only_not_service_fee(engine):
    _, wallet_id = _create_user_and_wallet(engine, level="BASIC")
    biller = RecordingBiller()
    # Keep clock aligned with PostgreSQL's current Cairo calendar day.
    clock = {"now": datetime.now(CAIRO)}
    svc = _build_payment_service(engine, biller, clock)

    # Prior payment with bill amount 4,990.00 + high fee 250.00
    first = svc.submit(
        PaymentRequest(
            wallet_id=wallet_id,
            bill_reference="BILL-DAY-1",
            amount=Decimal("4990.00"),
            fee=Decimal("250.00"),
            idempotency_key=f"idem-{uuid.uuid4()}",
        )
    )
    assert first.status is PaymentStatus.COMPLETED

    # Remaining bill allowance for BASIC (5,000.00) is 10.00 regardless of fee.
    second = svc.submit(
        PaymentRequest(
            wallet_id=wallet_id,
            bill_reference="BILL-DAY-2",
            amount=Decimal("10.00"),
            fee=Decimal("50.00"),
            idempotency_key=f"idem-{uuid.uuid4()}",
        )
    )
    assert second.status is PaymentStatus.COMPLETED


def test_fifth_succeeds_sixth_blocks_10m_replay_ignored_and_expiry_restores_active(engine):
    user_id, wallet_id = _create_user_and_wallet(engine)
    biller = RecordingBiller()
    # Offset +1s ahead of DB wall clock so DB-inserted created_at is <= clock["now"].
    base_time = datetime.now(CAIRO) + timedelta(seconds=1)
    clock = {"now": base_time}
    svc = _build_payment_service(engine, biller, clock)

    # Requests 1..5 within 60s succeed
    for i in range(5):
        clock["now"] = base_time + timedelta(seconds=i * 5)
        res = svc.submit(
            PaymentRequest(
                wallet_id=wallet_id,
                bill_reference=f"BILL-V-{i}",
                amount=Decimal("20.00"),
                fee=Decimal("2.00"),
                idempotency_key=f"idem-v-{i}-{uuid.uuid4()}",
            )
        )
        assert res.status is PaymentStatus.COMPLETED

    # 6th request within 60s -> REJECTED + 10-min VELOCITY block
    clock["now"] = base_time + timedelta(seconds=30)
    sixth_key = f"idem-v-6-{uuid.uuid4()}"
    sixth = svc.submit(
        PaymentRequest(
            wallet_id=wallet_id,
            bill_reference="BILL-V-6",
            amount=Decimal("20.00"),
            fee=Decimal("2.00"),
            idempotency_key=sixth_key,
        )
    )
    assert sixth.status is PaymentStatus.REJECTED
    assert len(biller.calls) == 5

    with engine.begin() as conn:
        user_status, block_until = conn.execute(
            text(
                "SELECT u.account_status, ab.blocked_until "
                "FROM users u "
                "JOIN account_blocks ab ON ab.user_id = u.user_id "
                "WHERE u.user_id = :uid AND ab.block_type = 'VELOCITY' AND ab.lifted_at IS NULL"
            ),
            {"uid": user_id},
        ).one()
    assert user_status == "BLOCKED"
    assert block_until == clock["now"] + timedelta(minutes=10)

    # Idempotent replay of the 6th request does not add new velocity attempts or extend block
    replay = svc.submit(
        PaymentRequest(
            wallet_id=wallet_id,
            bill_reference="BILL-V-6",
            amount=Decimal("20.00"),
            fee=Decimal("2.00"),
            idempotency_key=sixth_key,
        )
    )
    assert replay.status is PaymentStatus.REJECTED

    # Advance past the 10-minute velocity block -> account_status returns to ACTIVE
    clock["now"] = block_until + timedelta(seconds=1)
    after_expiry = svc.submit(
        PaymentRequest(
            wallet_id=wallet_id,
            bill_reference="BILL-AFTER-BLOCK",
            amount=Decimal("20.00"),
            fee=Decimal("2.00"),
            idempotency_key=f"idem-after-{uuid.uuid4()}",
        )
    )
    assert after_expiry.status is PaymentStatus.COMPLETED

    with engine.begin() as conn:
        restored_status = conn.execute(
            text("SELECT account_status FROM users WHERE user_id = :uid"),
            {"uid": user_id},
        ).scalar_one()
    assert restored_status == "ACTIVE"


def test_agent_payment_checks_agent_status_ignoring_customer_block(engine):
    customer_id, _ = _create_user_and_wallet(engine, status="BLOCKED")
    agent_id, agent_wallet_id = _create_user_and_wallet(engine, role="AGENT", status="ACTIVE")
    biller = RecordingBiller()
    clock = {"now": datetime.now(CAIRO)}
    svc = _build_payment_service(engine, biller, clock)

    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO account_blocks "
                "(block_id, user_id, reason, blocked_until, created_by, created_at, lifted_at, block_type) "
                "VALUES (:bid, :uid, 'customer blocked', NULL, NULL, :now, NULL, 'MANUAL')"
            ),
            {"bid": uuid.uuid4(), "uid": customer_id, "now": clock["now"]},
        )

    res = svc.submit(
        PaymentRequest(
            wallet_id=agent_wallet_id,
            bill_reference="BILL-AGENT-1",
            amount=Decimal("50.00"),
            fee=Decimal("5.00"),
            idempotency_key=f"idem-agent-{uuid.uuid4()}",
            agent_id=agent_id,
        )
    )
    assert res.status is PaymentStatus.COMPLETED