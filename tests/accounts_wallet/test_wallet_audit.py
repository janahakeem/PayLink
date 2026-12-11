from decimal import Decimal

from sqlalchemy import text


def _audit_actions(engine, wallet_id):
    with engine.connect() as conn:
        rows = conn.execute(
            text(
                "SELECT action, reason FROM audit_logs "
                "WHERE entity_type = 'WALLET' AND entity_id = :w ORDER BY created_at"
            ),
            {"w": wallet_id},
        ).all()
    return [(a, r) for a, r in rows]


def test_credit_writes_audit_record(wallet_service, make_wallet, engine):
    wallet_id = make_wallet()
    wallet_service.credit(wallet_id, Decimal("100.00"), "TOPUP", "TOPUP-1")
    assert _audit_actions(engine, wallet_id) == [("CREDIT", "TOPUP-1")]


def test_hold_writes_audit_record(wallet_service, make_wallet, engine):
    wallet_id = make_wallet(available=Decimal("500.00"))
    wallet_service.hold(wallet_id, Decimal("100.00"), "PAY-1")
    assert _audit_actions(engine, wallet_id) == [("HOLD", "PAY-1")]


def test_release_writes_audit_record(wallet_service, make_wallet, engine):
    wallet_id = make_wallet(available=Decimal("500.00"))
    wallet_service.hold(wallet_id, Decimal("100.00"), "PAY-1")
    wallet_service.release_hold("PAY-1")
    assert [a for a, _ in _audit_actions(engine, wallet_id)] == ["HOLD", "RELEASE"]


def test_capture_writes_audit_record(wallet_service, make_wallet, engine):
    wallet_id = make_wallet(available=Decimal("500.00"))
    wallet_service.hold(wallet_id, Decimal("102.50"), "PAY-1")
    wallet_service.capture("PAY-1", Decimal("100.00"), Decimal("2.50"))
    assert [a for a, _ in _audit_actions(engine, wallet_id)] == ["HOLD", "CAPTURE"]


def test_repeated_credit_writes_one_audit_record(wallet_service, make_wallet, engine):
    wallet_id = make_wallet()
    wallet_service.credit(wallet_id, Decimal("100.00"), "TOPUP", "TOPUP-1")
    wallet_service.credit(wallet_id, Decimal("100.00"), "TOPUP", "TOPUP-1")
    assert len(_audit_actions(engine, wallet_id)) == 1