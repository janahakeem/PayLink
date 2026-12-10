from decimal import Decimal

import pytest
from sqlalchemy import text

from app.common.errors import HoldNotFound, WalletError
from app.common.system_accounts import (
    BILLER_SETTLEMENT_WALLET_ID,
    FEE_INCOME_WALLET_ID,
)


def test_capture_moves_money_to_biller_and_fee(wallet_service, make_wallet):
    wallet_id = make_wallet(available=Decimal("500.00"))
    wallet_service.hold(wallet_id, Decimal("352.50"), "PAY-1")

    wallet_service.capture("PAY-1", Decimal("350.00"), Decimal("2.50"))

    assert wallet_service.get_balance(wallet_id) == {
        "available": Decimal("147.50"),
        "held": Decimal("0.00"),
    }
    assert wallet_service.get_balance(BILLER_SETTLEMENT_WALLET_ID)[
        "available"
    ] == Decimal("350.00")
    assert wallet_service.get_balance(FEE_INCOME_WALLET_ID)["available"] == Decimal(
        "2.50"
    )


def test_capture_entries_sum_to_zero(wallet_service, make_wallet, engine):
    wallet_id = make_wallet(available=Decimal("500.00"))
    wallet_service.hold(wallet_id, Decimal("352.50"), "PAY-1")
    wallet_service.capture("PAY-1", Decimal("350.00"), Decimal("2.50"))

    with engine.connect() as conn:
        total = conn.execute(
            text(
                "SELECT SUM(amount) FROM ledger_entries "
                "WHERE reference = 'PAY-1' AND entry_type IN ('CAPTURE', 'FEE')"
            )
        ).scalar()
    assert total == Decimal("0.00")


def test_capture_unknown_hold_raises(wallet_service):
    with pytest.raises(HoldNotFound):
        wallet_service.capture("NOPE", Decimal("10.00"), Decimal("1.00"))


def test_capture_amounts_must_match_hold(wallet_service, make_wallet):
    wallet_id = make_wallet(available=Decimal("500.00"))
    wallet_service.hold(wallet_id, Decimal("352.50"), "PAY-1")

    with pytest.raises(WalletError):
        wallet_service.capture("PAY-1", Decimal("100.00"), Decimal("2.50"))


def test_capture_twice_is_rejected(wallet_service, make_wallet):
    wallet_id = make_wallet(available=Decimal("500.00"))
    wallet_service.hold(wallet_id, Decimal("352.50"), "PAY-1")
    wallet_service.capture("PAY-1", Decimal("350.00"), Decimal("2.50"))

    with pytest.raises(HoldNotFound):
        wallet_service.capture("PAY-1", Decimal("350.00"), Decimal("2.50"))
