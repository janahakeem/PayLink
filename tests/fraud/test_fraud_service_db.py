from datetime import datetime, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo
import uuid

import pytest


from sqlalchemy import text

from app.fraud.domain.chain import FraudRejection
from app.fraud.domain.service import SqlFraudCheckService

pytestmark = pytest.mark.usefixtures("clean_fraud_tables")

CAIRO = ZoneInfo("Africa/Cairo")



def test_cairo_midnight_starts_a_new_daily_limit_day(
    engine, make_user_wallet, insert_payment
):
    user_id, wallet_id = make_user_wallet()
    just_before_midnight = datetime(2026, 12, 10, 23, 59, 59, tzinfo=CAIRO)
    midnight = datetime(2026, 12, 11, 0, 0, 0, tzinfo=CAIRO)
    insert_payment(
        wallet_id=wallet_id,
        created_at=just_before_midnight,
        amount=Decimal("4990.00"),
        status="COMPLETED",
    )

    SqlFraudCheckService(engine).check(
        wallet_id, Decimal("20.00"), midnight, payment_id=uuid.uuid4()
    )


def test_daily_limit_counts_bill_amount_not_service_fee(
    engine, make_user_wallet, insert_payment
):
    _, wallet_id = make_user_wallet()
    now = datetime(2026, 12, 11, 12, 0, tzinfo=CAIRO)
    insert_payment(
        wallet_id=wallet_id,
        created_at=now - timedelta(minutes=1),
        amount=Decimal("4990.00"),
        service_fee=Decimal("900.00"),
        status="COMPLETED",
    )

    # 4,990 prior bill amount + 10 current bill amount equals the limit.
    SqlFraudCheckService(engine).check(
        wallet_id, Decimal("10.00"), now, payment_id=uuid.uuid4()
    )


def test_daily_limit_rejects_bill_amount_over_daily_cap(
    engine, make_user_wallet, insert_payment
):
    _, wallet_id = make_user_wallet()
    now = datetime(2026, 12, 11, 12, 0, tzinfo=CAIRO)
    insert_payment(
        wallet_id=wallet_id,
        created_at=now - timedelta(minutes=1),
        amount=Decimal("4990.00"),
        status="FUNDS_HELD",
    )

    with pytest.raises(FraudRejection) as exc:
        SqlFraudCheckService(engine).check(
            wallet_id, Decimal("10.01"), now, payment_id=uuid.uuid4()
        )
    assert exc.value.code == "DAILY_LIMIT_EXCEEDED"


def test_daily_limit_includes_all_four_qualifying_statuses(
    engine, make_user_wallet, insert_payment
):
    _, wallet_id = make_user_wallet()
    now = datetime(2026, 12, 11, 12, 0, tzinfo=CAIRO)
    for index, status in enumerate(
        ("COMPLETED", "FUNDS_HELD", "SENT_TO_BILLER", "UNKNOWN")
    ):
        insert_payment(
            wallet_id=wallet_id,
            created_at=now - timedelta(minutes=index + 1),
            amount=Decimal("1250.00"),
            status=status,
        )

    with pytest.raises(FraudRejection) as exc:
        SqlFraudCheckService(engine).check(
            wallet_id, Decimal("5.00"), now, payment_id=uuid.uuid4()
        )
    assert exc.value.code == "DAILY_LIMIT_EXCEEDED"


def test_daily_limit_excludes_non_counted_payment_statuses(
    engine, make_user_wallet, insert_payment
):
    _, wallet_id = make_user_wallet()
    now = datetime(2026, 12, 11, 12, 0, tzinfo=CAIRO)
    for status in ("FAILED", "REJECTED", "REFUNDED"):
        insert_payment(
            wallet_id=wallet_id,
            created_at=now - timedelta(minutes=1),
            amount=Decimal("2000.00"),
            status=status,
        )

    SqlFraudCheckService(engine).check(
        wallet_id, Decimal("100.00"), now, payment_id=uuid.uuid4()
    )


def test_fifth_request_passes_and_sixth_creates_ten_minute_block_and_audit(
    engine, make_user_wallet, insert_payment
):
    user_id, wallet_id = make_user_wallet()
    now = datetime(2026, 12, 11, 12, 0, tzinfo=CAIRO)
    service = SqlFraudCheckService(engine)

    for seconds_ago in (10, 9, 8, 7):
        insert_payment(
            wallet_id=wallet_id,
            created_at=now - timedelta(seconds=seconds_ago),
        )
    fifth_id = insert_payment(wallet_id=wallet_id, created_at=now)
    service.check(
        wallet_id, Decimal("10.00"), now, payment_id=fifth_id
    )

    sixth_now = now + timedelta(seconds=1)
    # The four earlier requests plus the successful fifth request are the
    # five prior requests seen by the sixth request.
    sixth_id = insert_payment(wallet_id=wallet_id, created_at=sixth_now)

    with pytest.raises(FraudRejection) as exc:
        service.check(
            wallet_id, Decimal("10.00"), sixth_now, payment_id=sixth_id
        )
    assert exc.value.code == "VELOCITY_LIMIT_EXCEEDED"
    assert exc.value.trigger_velocity_block is True

    with engine.begin() as conn:
        block = conn.execute(
            text(
                "SELECT block_type, reason, blocked_until FROM account_blocks "
                "WHERE user_id = :user_id AND lifted_at IS NULL"
            ),
            {"user_id": user_id},
        ).mappings().one()
        user_status = conn.execute(
            text("SELECT account_status FROM users WHERE user_id = :user_id"),
            {"user_id": user_id},
        ).scalar_one()
        audit = conn.execute(
            text(
                "SELECT actor_id, actor_type, action, entity_type, entity_id, reason "
                "FROM audit_logs WHERE entity_id = :user_id"
            ),
            {"user_id": user_id},
        ).mappings().one()

    assert block["block_type"] == "VELOCITY"
    assert block["reason"] == "VELOCITY_LIMIT_EXCEEDED"
    assert block["blocked_until"] == sixth_now + timedelta(minutes=10)
    assert user_status == "BLOCKED"
    assert audit["actor_id"] is None
    assert audit["actor_type"] == "SYSTEM:FraudChecker"
    assert audit["action"] == "VELOCITY_BLOCK"
    assert audit["entity_type"] == "USER"
    assert audit["entity_id"] == user_id
    assert audit["reason"] == "VELOCITY_LIMIT_EXCEEDED"


def test_expired_velocity_block_restores_blocked_user_to_active(
    engine, make_user_wallet
):
    user_id, wallet_id = make_user_wallet(status="BLOCKED")
    now = datetime(2026, 12, 11, 12, 0, tzinfo=CAIRO)
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO account_blocks "
                "(block_id, user_id, reason, blocked_until, created_by, "
                "created_at, lifted_at, block_type) "
                "VALUES (:block_id, :user_id, 'old velocity', :until, NULL, "
                ":created_at, NULL, 'VELOCITY')"
            ),
            {
                "block_id": uuid.uuid4(),
                "user_id": user_id,
                "until": now - timedelta(seconds=1),
                "created_at": now - timedelta(minutes=11),
            },
        )

    SqlFraudCheckService(engine).check(
        wallet_id, Decimal("10.00"), now, payment_id=uuid.uuid4()
    )
    with engine.begin() as conn:
        status = conn.execute(
            text("SELECT account_status FROM users WHERE user_id = :user_id"),
            {"user_id": user_id},
        ).scalar_one()
    assert status == "ACTIVE"


def test_active_manual_block_is_never_auto_removed(
    engine, make_user_wallet
):
    user_id, wallet_id = make_user_wallet(status="BLOCKED")
    now = datetime(2026, 12, 11, 12, 0, tzinfo=CAIRO)
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO account_blocks "
                "(block_id, user_id, reason, blocked_until, created_by, "
                "created_at, lifted_at, block_type) "
                "VALUES (:block_id, :user_id, 'manual review', NULL, NULL, "
                ":created_at, NULL, 'MANUAL')"
            ),
            {
                "block_id": uuid.uuid4(),
                "user_id": user_id,
                "created_at": now - timedelta(days=1),
            },
        )

    with pytest.raises(FraudRejection) as exc:
        SqlFraudCheckService(engine).check(
            wallet_id, Decimal("10.00"), now, payment_id=uuid.uuid4()
        )
    assert exc.value.code == "ACCOUNT_BLOCKED"
    with engine.begin() as conn:
        status = conn.execute(
            text("SELECT account_status FROM users WHERE user_id = :user_id"),
            {"user_id": user_id},
        ).scalar_one()
    assert status == "BLOCKED"


def test_agent_payment_checks_agent_not_customer(
    engine, make_user_wallet
):
    customer_id, wallet_id = make_user_wallet()
    agent_id, _ = make_user_wallet(role="AGENT")
    now = datetime(2026, 12, 11, 12, 0, tzinfo=CAIRO)

    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO account_blocks "
                "(block_id, user_id, reason, blocked_until, created_by, "
                "created_at, lifted_at, block_type) "
                "VALUES (:block_id, :user_id, 'customer manual block', NULL, "
                "NULL, :created_at, NULL, 'MANUAL')"
            ),
            {
                "block_id": uuid.uuid4(),
                "user_id": customer_id,
                "created_at": now,
            },
        )

    service = SqlFraudCheckService(engine)
    # Customer is blocked, but the agent is the paying account.
    service.check(
        wallet_id,
        Decimal("10.00"),
        now,
        agent_id=agent_id,
        payment_id=uuid.uuid4(),
    )

    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO account_blocks "
                "(block_id, user_id, reason, blocked_until, created_by, "
                "created_at, lifted_at, block_type) "
                "VALUES (:block_id, :user_id, 'agent manual block', NULL, "
                "NULL, :created_at, NULL, 'MANUAL')"
            ),
            {
                "block_id": uuid.uuid4(),
                "user_id": agent_id,
                "created_at": now,
            },
        )

    with pytest.raises(FraudRejection) as exc:
        service.check(
            wallet_id,
            Decimal("10.00"),
            now,
            agent_id=agent_id,
            payment_id=uuid.uuid4(),
        )
    assert exc.value.code == "ACCOUNT_BLOCKED"


def test_payment_id_is_excluded_from_velocity_count(
    engine, make_user_wallet, insert_payment
):
    _, wallet_id = make_user_wallet()
    now = datetime(2026, 12, 11, 12, 0, tzinfo=CAIRO)
    for seconds_ago in (5, 4, 3, 2, 1):
        insert_payment(
            wallet_id=wallet_id,
            created_at=now - timedelta(seconds=seconds_ago),
        )
    current_payment_id = insert_payment(wallet_id=wallet_id, created_at=now)

    # Five prior requests are still five; the pre-inserted current row is excluded.
    with pytest.raises(FraudRejection) as exc:
        SqlFraudCheckService(engine).check(
            wallet_id,
            Decimal("10.00"),
            now,
            payment_id=current_payment_id,
        )
    assert exc.value.code == "VELOCITY_LIMIT_EXCEEDED"


def test_replay_bypasses_velocity_rule_in_database_service(
    engine, make_user_wallet, insert_payment
):
    _, wallet_id = make_user_wallet()
    now = datetime(2026, 12, 11, 12, 0, tzinfo=CAIRO)
    for seconds_ago in range(1, 8):
        insert_payment(
            wallet_id=wallet_id,
            created_at=now - timedelta(seconds=seconds_ago),
        )

    SqlFraudCheckService(engine).check(
        wallet_id,
        Decimal("10.00"),
        now,
        payment_id=uuid.uuid4(),
        is_replay=True,
    )


def test_active_velocity_block_is_not_extended_on_retry(
    engine, make_user_wallet
):
    user_id, wallet_id = make_user_wallet(status="BLOCKED")
    now = datetime(2026, 12, 11, 12, 0, tzinfo=CAIRO)
    original_expiry = now + timedelta(minutes=4)
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO account_blocks "
                "(block_id, user_id, reason, blocked_until, created_by, "
                "created_at, lifted_at, block_type) "
                "VALUES (:block_id, :user_id, 'velocity', :until, NULL, "
                ":created_at, NULL, 'VELOCITY')"
            ),
            {
                "block_id": uuid.uuid4(),
                "user_id": user_id,
                "until": original_expiry,
                "created_at": now - timedelta(minutes=6),
            },
        )

    with pytest.raises(FraudRejection) as exc:
        SqlFraudCheckService(engine).check(
            wallet_id, Decimal("10.00"), now, payment_id=uuid.uuid4()
        )
    assert exc.value.code == "ACCOUNT_BLOCKED"

    with engine.begin() as conn:
        blocks = conn.execute(
            text(
                "SELECT blocked_until FROM account_blocks "
                "WHERE user_id = :user_id AND block_type = 'VELOCITY' "
                "AND lifted_at IS NULL"
            ),
            {"user_id": user_id},
        ).all()
    assert len(blocks) == 1
    assert blocks[0][0] == original_expiry