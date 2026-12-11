from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from threading import Barrier

from app.common.errors import InsufficientFunds


def _try_hold(wallet_service, barrier, wallet_id, amount, ref):
    barrier.wait()  # release all threads at the same moment
    try:
        wallet_service.hold(wallet_id, amount, ref)
        return "ok"
    except InsufficientFunds:
        return "rejected"


def test_two_simultaneous_holds_only_one_succeeds(wallet_service, make_wallet):
    wallet_id = make_wallet(available=Decimal("500.00"))
    barrier = Barrier(2)

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [
            pool.submit(_try_hold, wallet_service, barrier, wallet_id, Decimal("300.00"), ref)
            for ref in ("PAY-A", "PAY-B")
        ]
        results = sorted(f.result() for f in futures)

    assert results == ["ok", "rejected"]
    assert wallet_service.get_balance(wallet_id) == {
        "available": Decimal("200.00"),
        "held": Decimal("300.00"),
    }


def test_many_simultaneous_holds_never_overdraw(wallet_service, make_wallet):
    wallet_id = make_wallet(available=Decimal("350.00"))
    barrier = Barrier(10)

    with ThreadPoolExecutor(max_workers=10) as pool:
        futures = [
            pool.submit(_try_hold, wallet_service, barrier, wallet_id, Decimal("100.00"), f"PAY-{i}")
            for i in range(10)
        ]
        results = [f.result() for f in futures]

    assert results.count("ok") == 3
    assert results.count("rejected") == 7
    balance = wallet_service.get_balance(wallet_id)
    assert balance["available"] == Decimal("50.00")
    assert balance["held"] == Decimal("300.00")
    assert balance["available"] >= 0