"""Unit & mock-server integration tests for Biller Integration adapters & Factory."""

import hashlib
import hmac
import json
from decimal import Decimal
from uuid import uuid4

import httpx
import pytest
from fastapi.testclient import TestClient

from app.biller_integration.adapters.aquaco import AquaCoAdapter
from app.biller_integration.adapters.electroco import ElectroCoAdapter
from app.biller_integration.adapters.topupnet import TopUpNetAdapter
from app.biller_integration.domain.config import load_biller_config
from app.biller_integration.domain.factory import BillerAdapterFactory
from app.biller_integration.domain.gateway import RoutingBillerGateway
from app.biller_integration.domain.ports import BillerUnavailableError, InquiryResult
from app.payments.domain.idempotency import PaymentService
from app.payments.domain.lifecycle import PaymentStatus
from app.payments.domain.ports import BillerCallResult, BillerOutcome, PaymentRequest
from mocks.aquaco.app import app as aquaco_app
from mocks.topupnet.app import app as topupnet_app
from tests.payments.fakes import FakeIdempotencyStore, FakeWallet


def test_electroco_v2_uses_piasters_and_signs_requests():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["path"] = request.url.path
        seen["headers"] = dict(request.headers)
        seen["body"] = request.content
        payload = json.loads(request.content.decode("utf-8"))
        seen["payload"] = payload
        if request.url.path == "/api/v2/inquiries":
            return httpx.Response(
                200, json={"billAmountPiasters": 35050, "status": "FOUND"}
            )
        return httpx.Response(200, json={"status": "CONFIRMED"})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    adapter = ElectroCoAdapter(
        "http://electroco.local",
        api_version="v2",
        signing_secret="test-secret",
        client=client,
        timestamp_fn=lambda: 1700000000,
    )

    inquiry = adapter.inquire("METER-42")
    assert inquiry.amount_due == Decimal("350.50")
    assert inquiry.is_verified is True

    result = adapter.pay("PAY-1", "METER-42", Decimal("350.50"))
    assert result.outcome is BillerOutcome.CONFIRMED
    assert seen["path"] == "/api/v2/payments"
    assert seen["payload"] == {
        "transactionRef": "PAY-1",
        "subscriberMeter": "METER-42",
        "amountPiasters": 35050,
    }
    expected_sig = hmac.new(
        b"test-secret",
        b"1700000000." + seen["body"],
        hashlib.sha256,
    ).hexdigest()
    assert seen["headers"]["x-electroco-timestamp"] == "1700000000"
    assert seen["headers"]["x-electroco-signature"] == expected_sig


def test_electroco_signing_secret_is_not_stored_in_default_config(monkeypatch):
    monkeypatch.delenv("ELECTROCO_SIGNING_SECRET", raising=False)

    config = load_biller_config()

    assert "signing_secret" not in config["billers"]["ELECTROCO"]


def test_electroco_signing_secret_is_loaded_from_environment(monkeypatch):
    monkeypatch.setenv("ELECTROCO_SIGNING_SECRET", "env-test-secret")

    config = load_biller_config()

    assert config["billers"]["ELECTROCO"]["signing_secret"] == "env-test-secret"


def test_electroco_v2_factory_requires_environment_secret(monkeypatch):
    monkeypatch.delenv("ELECTROCO_SIGNING_SECRET", raising=False)

    with pytest.raises(ValueError, match="ELECTROCO_SIGNING_SECRET is required"):
        BillerAdapterFactory().build_all(load_biller_config())


def test_electroco_v1_uses_pounds_without_signing():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["path"] = request.url.path
        seen["headers"] = dict(request.headers)
        seen["payload"] = json.loads(request.content.decode("utf-8"))
        return httpx.Response(200, json={"status": "confirmed"})

    adapter = ElectroCoAdapter(
        "http://electroco.local",
        api_version="v1",
        client=httpx.Client(transport=httpx.MockTransport(handler)),
    )
    result = adapter.pay("PAY-1", "METER-1", Decimal("120.00"))
    assert result.outcome is BillerOutcome.CONFIRMED
    assert seen["path"] == "/api/v1/payments"
    assert seen["payload"] == {
        "payment_reference": "PAY-1",
        "meter_number": "METER-1",
        "amount": "120.00",
    }
    assert "x-electroco-signature" not in seen["headers"]


def test_electroco_timeout_returns_timeout_outcome():
    def slow_handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timed out after 10s", request=request)

    adapter = ElectroCoAdapter(
        "http://electroco.local",
        api_version="v2",
        signing_secret="test-secret",
        client=httpx.Client(transport=httpx.MockTransport(slow_handler)),
    )
    result = adapter.pay("PAY-SLOW", "METER-1", Decimal("350.00"))
    assert result.outcome is BillerOutcome.TIMEOUT


def test_aquaco_adapter_against_real_soap_mock_server(monkeypatch):
    async def _no_delay(_: float) -> None:
        return None

    monkeypatch.setattr("mocks.aquaco.app.asyncio.sleep", _no_delay)
    monkeypatch.setenv("AQUACO_BILL_AMOUNT", "275.00")
    monkeypatch.setenv("AQUACO_FAILURE_MODE", "none")

    client = TestClient(aquaco_app)
    adapter = AquaCoAdapter("http://aquaco/soap", client=client)

    inquiry = adapter.inquire("ACC-100")
    assert inquiry.amount_due == Decimal("275.00")
    assert inquiry.is_verified is True

    ok = adapter.pay("PAY-OK", "ACC-100", Decimal("275.00"))
    assert ok.outcome is BillerOutcome.CONFIRMED

    # Hard Case #3: AquaCo refuses above bill amount with AQUA-3001
    refused = adapter.pay("PAY-OVER", "ACC-100", Decimal("300.00"))
    assert refused.outcome is BillerOutcome.REFUSED
    assert "AQUA-3001" in refused.reason


def test_aquaco_inquiry_failure_raises_biller_unavailable(monkeypatch):
    async def _no_delay(_: float) -> None:
        return None

    monkeypatch.setattr("mocks.aquaco.app.asyncio.sleep", _no_delay)
    monkeypatch.setenv("AQUACO_FAILURE_MODE", "inquiry")
    client = TestClient(aquaco_app)
    adapter = AquaCoAdapter("http://aquaco/soap", client=client)

    with pytest.raises(BillerUnavailableError, match="AQUA-1001"):
        adapter.inquire("ACC-100")


def test_topupnet_adapter_against_real_async_mock_server(monkeypatch):
    async def _noop(*args, **kwargs) -> None:
        return None

    monkeypatch.setattr("mocks.topupnet.app._post_callback", _noop)
    monkeypatch.setenv("TOPUPNET_FAILURE_MODE", "none")
    monkeypatch.setenv("TOPUPNET_CALLBACK_DELAY_SECONDS", "0.01")

    client = TestClient(topupnet_app)
    adapter = TopUpNetAdapter(
        "http://topupnet",
        callback_url="http://app:8000/api/v1/payments/callbacks/TOPUPNET",
        client=client,
    )

    inquiry = adapter.inquire("01000000001")
    assert inquiry.is_verified is False
    assert inquiry.amount_due is None

    accepted = adapter.pay("PAY-TOPUP-1", "01000000001", Decimal("50.00"))
    assert accepted.outcome is BillerOutcome.ACCEPTED

    monkeypatch.setenv("TOPUPNET_FAILURE_MODE", "accept")
    refused = adapter.pay("PAY-TOPUP-2", "01000000001", Decimal("50.00"))
    assert refused.outcome is BillerOutcome.REFUSED
    assert "TOPUPNET-1001" in refused.reason


def test_hard_case_8_adding_new_biller_touches_only_adapter_and_config():
    class GasCoAdapter:
        def __init__(self, endpoint: str) -> None:
            self.endpoint = endpoint
            self.calls = []

        def inquire(self, bill_reference: str) -> InquiryResult:
            return InquiryResult("GASCO", bill_reference, Decimal("90.00"), True)

        def pay(self, payment_ref: str, bill_reference: str, amount: Decimal) -> BillerCallResult:
            self.calls.append((payment_ref, bill_reference, amount))
            return BillerCallResult(BillerOutcome.CONFIRMED)

        def query(self, payment_ref: str) -> BillerCallResult:
            return BillerCallResult(BillerOutcome.CONFIRMED)

    factory = BillerAdapterFactory()
    factory.register("gasco", lambda entry, _t, _cb: GasCoAdapter(entry["base_url"]))
    gateway = RoutingBillerGateway.from_config(
        config={
            "timeout_seconds": 10.0,
            "callback_base_url": "http://localhost:8000",
            "billers": {
                "GASCO": {"adapter_key": "gasco", "base_url": "http://gasco.local"}
            },
        },
        factory=factory,
    )

    wallet = FakeWallet(Decimal("1000.00"))
    service = PaymentService(
        store=FakeIdempotencyStore(),
        wallet=wallet,
        biller=gateway,
    )
    res = service.submit(
        PaymentRequest(
            wallet_id=uuid4(),
            bill_reference="GAS-77",
            amount=Decimal("90.00"),
            fee=Decimal("2.50"),
            idempotency_key="gas-1",
            biller_code="GASCO",
        )
    )
    assert res.status is PaymentStatus.COMPLETED
    assert wallet.available == Decimal("907.50")
