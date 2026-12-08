from decimal import Decimal
from sqlalchemy import text
import pytest
from app.common.errors import HoldNotFound


def test_release_hold_moves_held_back_to_available_and_is_idempotent(
    engine, clean_db, wallet_service, make_wallet
):
    wallet_id = make_wallet(available=Decimal("500.00"))
    payment_ref = "PAY-TEST-RELEASE-001"

    wallet_service.hold(wallet_id=wallet_id, amount=Decimal("200.00"), payment_ref=payment_ref)
    assert wallet_service.get_balance(wallet_id) == {
        "available": Decimal("300.00"),
        "held": Decimal("200.00"),
    }

    wallet_service.release_hold(payment_ref=payment_ref)
    assert wallet_service.get_balance(wallet_id) == {
        "available": Decimal("500.00"),
        "held": Decimal("0.00"),
    }

    wallet_service.release_hold(payment_ref=payment_ref)
    assert wallet_service.get_balance(wallet_id) == {
        "available": Decimal("500.00"),
        "held": Decimal("0.00"),
    }

    with engine.connect() as conn:
        release_rows = conn.execute(
            text(
                """
                SELECT COUNT(*)
                FROM ledger_entries
                WHERE wallet_id = :w
                  AND reference = :r
                  AND entry_type = 'RELEASE'
                """
            ),
            {"w": wallet_id, "r": payment_ref},
        ).scalar_one()

        net_reference_sum = conn.execute(
            text(
                """
                SELECT COALESCE(SUM(amount), 0)
                FROM ledger_entries
                WHERE wallet_id = :w
                  AND reference = :r
                """
            ),
            {"w": wallet_id, "r": payment_ref},
        ).scalar_one()

    assert release_rows == 2
    assert Decimal(str(net_reference_sum)) == Decimal("0.00")

def test_release_hold_raises_error_when_hold_does_not_exist(
    wallet_service,
):
    with pytest.raises(HoldNotFound):
        wallet_service.release_hold(
            payment_ref="PAY-UNKNOWN-001"
        )