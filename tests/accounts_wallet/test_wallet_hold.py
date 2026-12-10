from decimal import Decimal


def test_hold_moves_available_to_held(wallet_service, make_wallet):
    wallet_id = make_wallet(available=Decimal("500.00"))

    wallet_service.hold(wallet_id, Decimal("352.50"), "PAY-1")

    assert wallet_service.get_balance(wallet_id) == {
        "available": Decimal("147.50"),
        "held": Decimal("352.50"),
    }
