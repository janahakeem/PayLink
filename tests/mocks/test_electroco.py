import hashlib
import hmac
import json
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

from app.biller_integration.adapters.electroco import ElectroCoAdapter
from app.payments.domain.ports import BillerOutcome
from mocks.electroco.app import app


def test_signed_v2_inquiry_and_payment_use_integer_piasters(monkeypatch):
    monkeypatch.setenv("ELECTROCO_SIGNING_SECRET", "test-secret")
    monkeypatch.setenv("ELECTROCO_BILL_AMOUNT", "275.50")
    monkeypatch.setenv("ELECTROCO_FAILURE_MODE", "none")
    client = TestClient(app)
    adapter = ElectroCoAdapter(
        "http://electroco",
        signing_secret="test-secret",
        client=client,
        timestamp_fn=lambda: 1700000000,
    )

    inquiry = adapter.inquire("METER-42")
    result = adapter.pay("PAY-42", "METER-42", Decimal("275.50"))
    query = adapter.query("PAY-42")

    assert inquiry.amount_due == Decimal("275.50")
    assert inquiry.is_verified is True
    assert result.outcome is BillerOutcome.CONFIRMED
    assert query.outcome is BillerOutcome.CONFIRMED


def test_electroco_mock_rejects_invalid_signature(monkeypatch):
    monkeypatch.setenv("ELECTROCO_SIGNING_SECRET", "test-secret")
    body = json.dumps(
        {"subscriberMeter": "METER-42"}, separators=(",", ":"), sort_keys=True
    ).encode()
    signature = hmac.new(
        b"wrong-secret",
        b"1700000000." + body,
        hashlib.sha256,
    ).hexdigest()
    client = TestClient(app)

    response = client.post(
        "/api/v2/inquiries",
        content=body,
        headers={
            "Content-Type": "application/json",
            "X-ElectroCo-Timestamp": "1700000000",
            "X-ElectroCo-Signature": signature,
        },
    )

    assert response.status_code == 401
    assert response.json()["message"] == "Invalid request signature"


def test_electroco_mock_can_be_configured_to_fail_payments(monkeypatch):
    monkeypatch.setenv("ELECTROCO_SIGNING_SECRET", "test-secret")
    monkeypatch.setenv("ELECTROCO_FAILURE_MODE", "payment")
    client = TestClient(app)
    adapter = ElectroCoAdapter(
        "http://electroco",
        signing_secret="test-secret",
        client=client,
        timestamp_fn=lambda: 1700000000,
    )

    result = adapter.pay("PAY-FAIL", "METER-42", Decimal("25.00"))

    assert result.outcome is BillerOutcome.REFUSED
    assert "ElectroCo payment is unavailable" in result.reason


def test_electroco_v2_adapter_requires_signing_secret():
    with pytest.raises(ValueError, match="signing secret is required"):
        ElectroCoAdapter("http://electroco")
