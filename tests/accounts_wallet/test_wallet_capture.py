
from decimal import Decimal
from uuid import UUID

def test_capture_moves_held_amount_to_biller_and_fee_wallets(
    engine, make_wallet, wallet_service
):
    customer_wallet_id = make_wallet(Decimal("500.00"))
    payment_ref = "PAY-TEST-CAPTURE-001"

    biller_wallet_id = UUID("00000000-0000-0000-0000-000000000102")
    fee_wallet_id = UUID("00000000-0000-0000-0000-000000000101")

    wallet_service.hold(
        wallet_id=customer_wallet_id,
        amount=Decimal("200.00"),
        payment_ref=payment_ref,
    )

    wallet_service.capture(
        payment_ref=payment_ref,
        biller_amount=Decimal("190.00"),
        fee_amount=Decimal("10.00"),
    )

    assert wallet_service.get_balance(customer_wallet_id) == {
        "available": Decimal("300.00"),
        "held": Decimal("0.00"),
    }

    assert wallet_service.get_balance(biller_wallet_id) == {
        "available": Decimal("190.00"),
        "held": Decimal("0.00"),
    }

    assert wallet_service.get_balance(fee_wallet_id) == {
        "available": Decimal("10.00"),
        "held": Decimal("0.00"),
    }
