import pytest
from sqlalchemy import text

from app.accounts_wallet.domain.accounts import AccountService
from app.common.errors import WalletError


@pytest.fixture
def account_service(engine):
    return AccountService(engine)


def test_register_creates_basic_customer_with_wallet(account_service, engine):
    user_id, wallet_id = account_service.register_customer(
        "Sara Ali", "01012345678", "29001011234567", "S3cret!pass"
    )

    with engine.connect() as conn:
        user = conn.execute(
            text("SELECT role, verification_level, password_hash FROM users WHERE user_id = :u"),
            {"u": user_id},
        ).one()
        wallet = conn.execute(
            text("SELECT user_id FROM wallets WHERE wallet_id = :w"),
            {"w": wallet_id},
        ).one()

    assert user.role == "CUSTOMER"
    assert user.verification_level == "BASIC"
    assert user.password_hash != "S3cret!pass"
    assert wallet.user_id == user_id


def test_duplicate_phone_is_rejected(account_service):
    account_service.register_customer("A", "01012345678", "29001011234567", "pw12345678")
    with pytest.raises(WalletError):
        account_service.register_customer("B", "01012345678", "29001011234568", "pw12345678")