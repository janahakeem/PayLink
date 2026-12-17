import sqlite3
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.pool import StaticPool

from app.common.db import get_engine
from app.main import app


@pytest.fixture
def empty_wallet_client(monkeypatch):
    monkeypatch.setitem(sqlite3.adapters, (UUID, sqlite3.PrepareProtocol), str)
    engine = create_engine(
        "sqlite://", poolclass=StaticPool, connect_args={"check_same_thread": False}
    )
    wallet_id = uuid4()
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE wallets (wallet_id TEXT PRIMARY KEY)"))
        conn.execute(
            text(
                "CREATE TABLE ledger_entries (wallet_id TEXT, entry_type TEXT, "
                "balance_type TEXT, amount NUMERIC, reference TEXT, created_at TEXT)"
            )
        )
        conn.execute(
            text("INSERT INTO wallets VALUES (:wallet)"), {"wallet": wallet_id}
        )
    monkeypatch.setitem(app.dependency_overrides, get_engine, lambda: engine)
    with TestClient(app) as client:
        yield client, wallet_id
    engine.dispose()


@pytest.mark.parametrize("endpoint", ["balance", "transactions"])
def test_unknown_wallet_returns_not_found(empty_wallet_client, endpoint):
    client, _ = empty_wallet_client
    response = client.get(f"/api/v1/accounts/wallets/{uuid4()}/{endpoint}")
    assert response.status_code == 404
    assert "not found" in response.json()["detail"]


def test_existing_empty_wallet_remains_valid(empty_wallet_client):
    client, wallet_id = empty_wallet_client
    path = f"/api/v1/accounts/wallets/{wallet_id}"
    balance = client.get(f"{path}/balance")
    assert balance.status_code == 200
    assert balance.json() == {"available": "0.00", "held": "0.00"}
    transactions = client.get(f"{path}/transactions")
    assert transactions.status_code == 200
    assert transactions.json() == {"transactions": []}
