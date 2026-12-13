from decimal import Decimal


def test_transactions_are_listed_oldest_first(wallet_service, make_wallet):
    wallet_id = make_wallet()
    wallet_service.credit(wallet_id, Decimal("500.00"), "TOPUP", "TOPUP-1")
    wallet_service.hold(wallet_id, Decimal("100.00"), "PAY-1")

    txs = wallet_service.get_transactions(wallet_id)

    assert [(t["entry_type"], t["balance_type"], t["amount"]) for t in txs] == [
        ("TOPUP", "AVAILABLE", Decimal("500.00")),
        ("HOLD", "AVAILABLE", Decimal("-100.00")),
        ("HOLD", "HELD", Decimal("100.00")),
    ]


def test_transactions_of_empty_wallet_is_empty(wallet_service, make_wallet):
    assert wallet_service.get_transactions(make_wallet()) == []