import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.accounts_wallet.domain.accounts import AccountService
from app.accounts_wallet.domain.service import WalletService
from app.common.errors import WalletError
from app.main import app


def _admin(account_service, engine):
    user_id, _ = account_service.register_customer(
        "Admin User", uuid.uuid4().hex[:11], uuid.uuid4().hex[:18], "password123"
    )
    with engine.begin() as conn:
        conn.execute(text("UPDATE users SET role = 'ADMIN' WHERE user_id = :u"), {"u": user_id})
    return user_id


def test_register_agent_and_validate_fields(engine):
    service = AccountService(engine)
    user_id, wallet_id = service.register_agent("Agent One", "01112345678", "12345678901234", "password123")
    with engine.connect() as conn:
        row = conn.execute(text("SELECT role FROM users WHERE user_id=:u"), {"u": user_id}).one()
        assert row.role == "AGENT"
        assert conn.execute(text("SELECT user_id FROM wallets WHERE wallet_id=:w"), {"w": wallet_id}).scalar_one() == user_id
    for values in [(" ", "01111111111", "12345678901234", "pw"),
                   ("A" * 101, "01111111112", "12345678901235", "pw"),
                   ("Name", "1" * 21, "12345678901236", "pw"),
                   ("Name", "01111111113", "1" * 21, "pw")]:
        with pytest.raises(WalletError):
            service.register_customer(*values)


def test_block_and_unblock_manual_and_keep_velocity(engine):
    service = AccountService(engine)
    user_id, _ = service.register_customer("Customer", "01211111111", "12345678901231", "pw")
    admin_id = _admin(service, engine)
    service.block_account(user_id, admin_id, "support investigation")
    with engine.begin() as conn:
        conn.execute(text("INSERT INTO account_blocks (block_id,user_id,reason,blocked_until,block_type) "
                          "VALUES (:b,:u,'velocity',:until,'VELOCITY')"),
                     {"b": uuid.uuid4(), "u": user_id, "until": datetime.now(timezone.utc)+timedelta(minutes=5)})
    service.unblock_account(user_id, admin_id, "manual review complete")
    with engine.connect() as conn:
        assert conn.execute(text("SELECT account_status FROM users WHERE user_id=:u"), {"u": user_id}).scalar_one() == "BLOCKED"
        assert conn.execute(text("SELECT lifted_at FROM account_blocks WHERE user_id=:u AND block_type='MANUAL'"), {"u": user_id}).scalar_one() is not None


def test_unblock_refuses_velocity_only(engine):
    service = AccountService(engine)
    user_id, _ = service.register_customer("Customer", "01211111112", "12345678901232", "pw")
    admin_id = _admin(service, engine)
    expiry = datetime.now(timezone.utc) + timedelta(minutes=5)
    with engine.begin() as conn:
        conn.execute(text("INSERT INTO account_blocks (block_id,user_id,reason,blocked_until,block_type) "
                          "VALUES (:b,:u,'velocity',:until,'VELOCITY')"),
                     {"b": uuid.uuid4(), "u": user_id, "until": expiry})
        conn.execute(text("UPDATE users SET account_status='BLOCKED' WHERE user_id=:u"), {"u": user_id})
    with pytest.raises(WalletError, match="VELOCITY block"):
        service.unblock_account(user_id, admin_id, "try", datetime.now(timezone.utc))


def test_top_up_card_and_unconfirmed_agent_cash(make_wallet, wallet_service):
    wallet_id = make_wallet()
    wallet_service.top_up(wallet_id, Decimal("125.50"), "CARD", "CARD-1")
    assert wallet_service.get_balance(wallet_id)["available"] == Decimal("125.50")
    with pytest.raises(WalletError, match="not confirmed"):
        wallet_service.top_up(wallet_id, Decimal("50"), "AGENT_CASH", "CASH-1", confirmed=False)
    assert wallet_service.get_balance(wallet_id)["available"] == Decimal("125.50")


@pytest.mark.parametrize("amount", [Decimal("9.99"), Decimal("20000.01")])
def test_top_up_rejects_outside_limits(make_wallet, wallet_service, amount):
    with pytest.raises(WalletError, match="between"):
        wallet_service.top_up(make_wallet(), amount, "CARD", f"LIMIT-{amount}")


def test_accounts_api_endpoints(engine):
    from app.common.db import get_engine

    app.dependency_overrides[get_engine] = lambda: engine
    try:
        client = TestClient(app)
        response = client.post("/api/v1/accounts/register", json={
            "full_name": "API User", "phone": "01055555555",
            "national_id": "29999999999999", "password": "password123"
        })
        assert response.status_code == 201
        user_id = response.json()["user_id"]
        wallet_id = response.json()["wallet_id"]

        accounts = AccountService(engine)
        admin_id, _ = accounts.register_customer(
            "API Admin", "01055555556", "29999999999998", "password123"
        )
        agent_id, _ = accounts.register_agent(
            "API Agent", "01055555557", "29999999999997", "password123"
        )
        with engine.begin() as conn:
            conn.execute(text("UPDATE users SET role='ADMIN' WHERE user_id=:u"), {"u": admin_id})

        admin_headers = {"X-Actor-Role": "ADMIN", "X-Actor-Id": str(admin_id)}
        assert client.post(f"/api/v1/accounts/{user_id}/verify", headers=admin_headers).status_code == 200
        assert client.post(f"/api/v1/accounts/{user_id}/block", json={"reason": "review"},
                           headers=admin_headers).status_code == 200
        assert client.post(f"/api/v1/accounts/{user_id}/unblock", json={"reason": "cleared"},
                           headers=admin_headers).status_code == 200

        top_up_response = client.post(
            f"/api/v1/accounts/wallets/{wallet_id}/top-up",
            json={"amount": "100.00", "source": "CARD", "reference": "API-CARD"},
        )
        assert top_up_response.status_code == 201
        agent_cash = client.post(
            f"/api/v1/accounts/wallets/{wallet_id}/top-up",
            json={"amount": "25.00", "source": "AGENT_CASH", "reference": "API-CASH"},
            headers={"X-Actor-Role": "AGENT", "X-Actor-Id": str(agent_id)},
        )
        assert agent_cash.status_code == 201
        balance = client.get(f"/api/v1/accounts/wallets/{wallet_id}/balance")
        assert balance.status_code == 200
        assert balance.json() == {"available": "125.00", "held": "0.00"}
        history = client.get(f"/api/v1/accounts/wallets/{wallet_id}/transactions")
        assert history.status_code == 200
        assert len(history.json()["transactions"]) == 2
    finally:
        app.dependency_overrides.clear()


def test_confirmed_agent_cash_top_up_is_audited_as_agent(engine, make_wallet, wallet_service):
    agent_service = AccountService(engine)
    agent_id, _ = agent_service.register_agent(
        "Cash Agent", "01077777771", "12345678901239", "password123"
    )
    wallet_id = make_wallet()
    wallet_service.top_up(
        wallet_id, Decimal("75.00"), "AGENT_CASH", "CASH-CONFIRMED",
        confirmed=True, actor_id=agent_id,
    )
    with engine.connect() as conn:
        audit = conn.execute(
            text("SELECT actor_id, actor_type, reason FROM audit_logs "
                 "WHERE entity_type='LEDGER_ENTRY' AND reason='WALLET_TOPUP_AGENT_CASH' "
                 "ORDER BY created_at DESC LIMIT 1")
        ).one()
    assert audit.actor_id == agent_id
    assert audit.actor_type == "AGENT"
    assert wallet_service.get_balance(wallet_id)["available"] == Decimal("75.00")


def test_agent_cash_requires_agent_actor(make_wallet, wallet_service):
    with pytest.raises(WalletError, match="requires an agent"):
        wallet_service.top_up(
            make_wallet(), Decimal("75.00"), "AGENT_CASH", "CASH-NO-AGENT"
        )
