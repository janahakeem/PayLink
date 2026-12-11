from decimal import Decimal

import pytest

from app.common.errors import WalletError


def test_credit_adds_to_available(wallet_service, make_wallet):
    wallet_id = make_wallet()

    wallet_service.credit(wallet_id, Decimal("500.00"), "TOPUP", "TOPUP-1")

    assert wallet_service.get_balance(wallet_id) == {
        "available": Decimal("500.00"),
        "held": Decimal("0.00"),
    }


def test_credit_is_idempotent_by_reference(wallet_service, make_wallet):
    wallet_id = make_wallet()

    wallet_service.credit(wallet_id, Decimal("500.00"), "TOPUP", "TOPUP-1")
    wallet_service.credit(wallet_id, Decimal("500.00"), "TOPUP", "TOPUP-1")

    assert wallet_service.get_balance(wallet_id)["available"] == Decimal("500.00")


def test_credit_rejects_zero_or_negative_amount(wallet_service, make_wallet):
    wallet_id = make_wallet()

    with pytest.raises(WalletError):
        wallet_service.credit(wallet_id, Decimal("0.00"), "TOPUP", "TOPUP-2")
    with pytest.raises(WalletError):
        wallet_service.credit(wallet_id, Decimal("-5.00"), "TOPUP", "TOPUP-3")


def test_credit_rejects_unknown_reason(wallet_service, make_wallet):
    wallet_id = make_wallet()

    with pytest.raises(WalletError):
        wallet_service.credit(wallet_id, Decimal("10.00"), "GIFT", "X-1")