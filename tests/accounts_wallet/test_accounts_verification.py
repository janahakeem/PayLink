import uuid
from decimal import Decimal

import pytest
from sqlalchemy import text

from app.accounts_wallet.domain.accounts import AccountService
from app.common.errors import WalletError


@pytest.fixture
def account_service(engine):
    return AccountService(engine)


def _register(account_service):
    return account_service.register_customer(
        "Sara Ali", "01012345678", "29001011234567", "S3cret!pass"
    )


def test_upgrade_to_verified_changes_level_and_audits(account_service, engine):
    user_id, _ = _register(account_service)
    admin_id, _ = account_service.register_customer(
        "Admin", "01099999999", "29001019999999", "S3cret!pass"
    )

    account_service.upgrade_to_verified(user_id, admin_id)

    with engine.connect() as conn:
        level = conn.execute(
            text("SELECT verification_level FROM users WHERE user_id = :u"),
            {"u": user_id},
        ).scalar_one()
        actions = conn.execute(
            text(
                "SELECT action FROM audit_logs WHERE entity_id = :u ORDER BY created_at"
            ),
            {"u": user_id},
        ).scalars().all()
    assert level == "VERIFIED"
    assert actions == ["REGISTER", "UPGRADE_TO_VERIFIED"]


def test_upgrade_unknown_user_is_rejected(account_service):
    with pytest.raises(WalletError):
        account_service.upgrade_to_verified(uuid.uuid4(), uuid.uuid4())


def test_daily_limits_come_from_config(account_service):
    assert account_service.daily_limit_for("BASIC") == Decimal("5000.00")
    assert account_service.daily_limit_for("VERIFIED") == Decimal("30000.00")


def test_unknown_level_is_rejected(account_service):
    with pytest.raises(WalletError):
        account_service.daily_limit_for("GOLD")