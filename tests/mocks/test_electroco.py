from time import perf_counter

import pytest
from fastapi.testclient import TestClient

from mocks.electroco.app import app

client = TestClient(app)


def test_inquiry_uses_meter_number_and_responds_under_one_second(monkeypatch):
    monkeypatch.setenv("ELECTROCO_BILL_AMOUNT", "350.00")
    monkeypatch.setenv("ELECTROCO_FAILURE_MODE", "none")
    started_at = perf_counter()

    response = client.post(
        "/api/v1/inquiries",
        json={"meter_number": "MTR-123"},
    )

    elapsed = perf_counter() - started_at
    assert response.status_code == 200
    assert response.json() == {
        "meter_number": "MTR-123",
        "bill_amount": "350.00",
        "status": "found",
    }
    assert elapsed < 1


def test_payment_is_confirmed_immediately_without_float_amounts(monkeypatch):
    monkeypatch.setenv("ELECTROCO_FAILURE_MODE", "none")

    response = client.post(
        "/api/v1/payments",
        json={
            "payment_reference": "PAY-123",
            "meter_number": "MTR-123",
            "amount": "125.40",
        },
    )

    assert response.status_code == 200
    assert response.json() == {
        "payment_reference": "PAY-123",
        "amount": "125.40",
        "status": "confirmed",
    }


@pytest.mark.parametrize(
    ("mode", "path", "payload"),
    [
        ("inquiry", "/api/v1/inquiries", {"meter_number": "MTR-123"}),
        (
            "payment",
            "/api/v1/payments",
            {
                "payment_reference": "PAY-123",
                "meter_number": "MTR-123",
                "amount": "125.40",
            },
        ),
    ],
)
def test_configured_failure_mode_fails_the_selected_operation(
    monkeypatch, mode, path, payload
):
    monkeypatch.setenv("ELECTROCO_FAILURE_MODE", mode)

    response = client.post(path, json=payload)

    assert response.status_code == 503
    assert "intentionally failed" in response.json()["detail"]
