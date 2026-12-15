"""US-05 / US-12: WalletService refuses bad input before touching the ledger."""
import uuid
from decimal import Decimal

import pytest
from sqlalchemy import text

from app.common.errors import InsufficientFunds, WalletError


def _freeze(engine, wallet_id):
    with engine.begin() as conn:
        conn.execute(
            text("UPDATE wallets SET status = 'FROZEN' WHERE wallet_id = :w"),
            {"w": wallet_id},
        )


def _entry_count(engine, wallet_id):
    with engine.connect() as conn:
        return conn.execute(
            text("SELECT count(*) FROM ledger_entries WHERE wallet_id = :w"),
            {"w": wallet_id},
        ).scalar_one()


@pytest.mark.parametrize("amount", [Decimal("0"), Decimal("-5.00")])
def test_hold_rejects_zero_and_negative_amounts(
    wallet_service, make_wallet, engine, amount
):
    wallet_id = make_wallet(available=Decimal("100.00"))
    before = _entry_count(engine, wallet_id)
    with pytest.raises(WalletError):
        wallet_service.hold(wallet_id, amount, "PAY-1")
    assert _entry_count(engine, wallet_id) == before
    assert wallet_service.get_balance(wallet_id) == {
        "available": Decimal("100.00"),
        "held": Decimal("0.00"),
    }


def test_hold_rejects_missing_wallet(wallet_service):
    with pytest.raises(WalletError) as caught:
        wallet_service.hold(uuid.uuid4(), Decimal("10.00"), "PAY-1")
    assert not isinstance(caught.value, InsufficientFunds)


def test_hold_rejects_frozen_wallet(wallet_service, make_wallet, engine):
    wallet_id = make_wallet(available=Decimal("100.00"))
    _freeze(engine, wallet_id)
    with pytest.raises(WalletError) as caught:
        wallet_service.hold(wallet_id, Decimal("10.00"), "PAY-1")
    assert not isinstance(caught.value, InsufficientFunds)
    assert wallet_service.get_balance(wallet_id)["held"] == Decimal("0.00")


def test_credit_rejects_missing_wallet(wallet_service):
    with pytest.raises(WalletError):
        wallet_service.credit(uuid.uuid4(), Decimal("10.00"), "TOPUP", "T-1")


def test_credit_rejects_frozen_wallet(wallet_service, make_wallet, engine):
    wallet_id = make_wallet()
    _freeze(engine, wallet_id)
    with pytest.raises(WalletError):
        wallet_service.credit(wallet_id, Decimal("10.00"), "TOPUP", "T-1")
    assert _entry_count(engine, wallet_id) == 0


@pytest.mark.parametrize(
    ("biller", "fee"),
    [
        (Decimal("0.00"), Decimal("2.50")),
        (Decimal("-100.00"), Decimal("2.50")),
        (Decimal("102.50"), Decimal("-2.50")),
        # totals equal the 102.50 hold, so only the sign checks can catch these
        (Decimal("105.00"), Decimal("-2.50")),
        (Decimal("-1.00"), Decimal("103.50")),
    ],
)
def test_capture_rejects_bad_amounts_and_keeps_the_hold(
    wallet_service, make_wallet, biller, fee
):
    wallet_id = make_wallet(available=Decimal("500.00"))
    wallet_service.hold(wallet_id, Decimal("102.50"), "PAY-1")
    with pytest.raises(WalletError):
        wallet_service.capture("PAY-1", biller, fee)
    # the hold is untouched and can still be captured correctly
    assert wallet_service.get_balance(wallet_id)["held"] == Decimal("102.50")
    wallet_service.capture("PAY-1", Decimal("100.00"), Decimal("2.50"))
    assert wallet_service.get_balance(wallet_id)["held"] == Decimal("0.00")


def test_release_after_capture_raises_wallet_error(wallet_service, make_wallet):
    wallet_id = make_wallet(available=Decimal("500.00"))
    wallet_service.hold(wallet_id, Decimal("102.50"), "PAY-1")
    wallet_service.capture("PAY-1", Decimal("100.00"), Decimal("2.50"))
    with pytest.raises(WalletError):
        wallet_service.release_hold("PAY-1")