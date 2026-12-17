import httpx
import pytest
from fastapi.testclient import TestClient

from mocks.topupnet.app import app

client = TestClient(app)
PAYMENT = {
    "clientReference": "PAY-123",
    "mobileNumber": "+201000000001",
    "topupAmount": "50.00",
    "callbackUrl": "http://callback.test/payments",
}


def test_payment_is_accepted_then_success_callback_is_sent(monkeypatch):
    callbacks = []

    async def record_callback(callback_url, payload):
        callbacks.append((callback_url, payload))

    monkeypatch.setattr("mocks.topupnet.app._post_callback", record_callback)
    monkeypatch.setenv("TOPUPNET_FAILURE_MODE", "none")
    monkeypatch.setenv("TOPUPNET_CALLBACK_RESULT", "success")
    monkeypatch.setenv("TOPUPNET_CALLBACK_DELAY_SECONDS", "0.01")

    response = client.post("/api/v1/payments", json=PAYMENT)

    assert response.status_code == 202
    assert response.json() == {"clientReference": "PAY-123", "status": "accepted"}
    assert len(callbacks) == 1
    callback_url, payload = callbacks[0]
    assert callback_url == PAYMENT["callbackUrl"]
    assert payload["clientReference"] == PAYMENT["clientReference"]
    assert payload["status"] == "success"
    assert payload["eventId"]


def test_failed_duplicate_callbacks_reuse_the_same_event_id(monkeypatch):
    callbacks = []

    async def record_callback(callback_url, payload):
        callbacks.append((callback_url, payload.copy()))

    monkeypatch.setattr("mocks.topupnet.app._post_callback", record_callback)
    monkeypatch.setenv("TOPUPNET_FAILURE_MODE", "callback")
    monkeypatch.setenv("TOPUPNET_DUPLICATE_CALLBACK", "true")
    monkeypatch.setenv("TOPUPNET_CALLBACK_DELAY_SECONDS", "0.01")

    response = client.post("/api/v1/payments", json=PAYMENT)

    assert response.status_code == 202
    assert [payload["status"] for _, payload in callbacks] == ["failed", "failed"]
    assert callbacks[0][1]["eventId"] == callbacks[1][1]["eventId"]
    assert callbacks[0][0] == callbacks[1][0] == PAYMENT["callbackUrl"]


def test_configured_acceptance_failure_does_not_schedule_callback(monkeypatch):
    callbacks = []

    async def record_callback(callback_url, payload):
        callbacks.append((callback_url, payload))

    monkeypatch.setattr("mocks.topupnet.app._post_callback", record_callback)
    monkeypatch.setenv("TOPUPNET_FAILURE_MODE", "accept")

    response = client.post("/api/v1/payments", json=PAYMENT)

    assert response.status_code == 503
    assert response.json()["detail"]["code"] == "TOPUPNET-1001"
    assert callbacks == []


@pytest.mark.parametrize("secret_env", ["TOPUPNET_CALLBACK_SECRET", "BILLER_CALLBACK_SECRET"])
def test_authenticated_callbacks_send_secret_only_to_trusted_url(monkeypatch, secret_env):
    requests = []
    real_client = httpx.AsyncClient

    def respond(request):
        requests.append(request)
        return httpx.Response(200)

    monkeypatch.setattr(
        "mocks.topupnet.app.httpx.AsyncClient",
        lambda **kwargs: real_client(transport=httpx.MockTransport(respond), **kwargs),
    )
    monkeypatch.delenv("TOPUPNET_CALLBACK_SECRET", raising=False)
    monkeypatch.delenv("BILLER_CALLBACK_SECRET", raising=False)
    monkeypatch.setenv(secret_env, "test-callback-secret")
    monkeypatch.setenv("TOPUPNET_TRUSTED_CALLBACK_URL", PAYMENT["callbackUrl"])
    monkeypatch.setenv("TOPUPNET_CALLBACK_DELAY_SECONDS", "0.01")
    monkeypatch.setenv("TOPUPNET_DUPLICATE_CALLBACK", "true")

    response = client.post("/api/v1/payments", json=PAYMENT)

    assert response.status_code == 202
    assert len(requests) == 2
    assert all(r.headers.get("X-Callback-Secret") == "test-callback-secret" for r in requests)
    assert all(str(r.url) == PAYMENT["callbackUrl"] for r in requests)


def test_authenticated_payment_rejects_untrusted_callback_url(monkeypatch):
    callbacks = []

    async def record_callback(callback_url, payload):
        callbacks.append(callback_url)

    monkeypatch.setattr("mocks.topupnet.app._post_callback", record_callback)
    monkeypatch.setenv("BILLER_CALLBACK_SECRET", "test-shared-secret")
    monkeypatch.delenv("TOPUPNET_CALLBACK_SECRET", raising=False)
    monkeypatch.setenv("TOPUPNET_TRUSTED_CALLBACK_URL", PAYMENT["callbackUrl"])

    response = client.post(
        "/api/v1/payments",
        json={**PAYMENT, "callbackUrl": "http://untrusted.test/payments"},
    )

    assert response.status_code == 422
    assert callbacks == []
