from fastapi.testclient import TestClient

from app.main import app
from tests.integration.conftest import TEST_DB_URL


def test_health_check_succeeds_against_real_postgres(engine, monkeypatch) -> None:
    monkeypatch.setenv("DATABASE_URL", TEST_DB_URL)
    client = TestClient(app)
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "service": "paylink"}
