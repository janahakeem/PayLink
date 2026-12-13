from fastapi.testclient import TestClient

from app.main import app, check_database

client = TestClient(app)


def test_health_check_returns_200_when_database_reachable(monkeypatch) -> None:
    monkeypatch.setenv("DATABASE_URL", "sqlite:///:memory:")
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "service": "paylink"}


def test_health_check_returns_503_when_database_missing(monkeypatch) -> None:
    monkeypatch.delenv("DATABASE_URL", raising=False)
    response = client.get("/health")
    assert response.status_code == 503
    assert response.json() == {
        "status": "unavailable",
        "service": "paylink",
        "database": "unreachable",
    }


def test_health_check_returns_503_when_database_unreachable(monkeypatch) -> None:
    monkeypatch.setenv(
        "DATABASE_URL", "postgresql+psycopg://bad:bad@127.0.0.1:1/unreachable"
    )
    assert check_database() is False
    response = client.get("/health")
    assert response.status_code == 503


def test_health_check_respects_dependency_override() -> None:
    app.dependency_overrides[check_database] = lambda: True
    try:
        response = client.get("/health")
        assert response.status_code == 200
        assert response.json() == {"status": "ok", "service": "paylink"}
    finally:
        app.dependency_overrides.clear()
