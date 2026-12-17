from decimal import Decimal
from uuid import uuid4

import httpx
import pytest

from app.biller_integration.adapters.aquaco import AquaCoAdapter
from app.biller_integration.adapters.electroco import ElectroCoAdapter
from app.biller_integration.adapters.topupnet import TopUpNetAdapter
from app.biller_integration.domain.gateway import RoutingBillerGateway
from app.biller_integration.domain.ports import BillerUnavailableError
from app.payments.domain.idempotency import PaymentService
from app.payments.domain.lifecycle import PaymentStatus
from app.payments.domain.ports import BillerOutcome, PaymentRequest
from tests.payments.fakes import FakeIdempotencyStore, FakeWallet


def test_unconfigured_biller_refusal_releases_entire_hold():
    wallet = FakeWallet(Decimal("1000.00"))
    service = PaymentService(FakeIdempotencyStore(), wallet, RoutingBillerGateway({}))

    result = service.submit(
        PaymentRequest(
            wallet_id=uuid4(),
            bill_reference="DEMO",
            amount=Decimal("100.00"),
            fee=Decimal("2.50"),
            idempotency_key="unconfigured",
            biller_code="NO_ADAPTER",
        )
    )

    assert result.status is PaymentStatus.REFUNDED
    assert wallet.available == Decimal("1000.00")
    assert not wallet.held
    assert len(wallet.released) == 1
    assert "NO_ADAPTER" in result.reason


def test_removing_adapter_does_not_refuse_an_unknown_payment():
    gateway = RoutingBillerGateway({})
    assert (
        gateway.query_payment("ELECTROCO", "PAY-123").outcome is BillerOutcome.TIMEOUT
    )


def test_missing_electroco_secret_does_not_disable_other_billers(monkeypatch):
    monkeypatch.delenv("ELECTROCO_SIGNING_SECRET", raising=False)
    monkeypatch.delenv("ELECTROCO_API_VERSION", raising=False)
    gateway = RoutingBillerGateway.from_config()

    assert gateway.inquire("TOPUPNET", "01000000001").is_verified is False
    with pytest.raises(BillerUnavailableError, match="ELECTROCO"):
        gateway.inquire("ELECTROCO", "METER-123")
    assert (
        gateway.send_payment(
            "ELECTROCO", "PAY-123", "METER-123", Decimal("25.00")
        ).outcome
        is BillerOutcome.REFUSED
    )
    assert (
        gateway.query_payment("ELECTROCO", "PAY-OLD").outcome is BillerOutcome.TIMEOUT
    )


@pytest.mark.parametrize("biller", ["electroco", "topupnet", "aquaco"])
@pytest.mark.parametrize("body", ["not a valid response", "{}"])
def test_unreadable_payment_or_query_outcome_stays_unknown(biller, body):
    with httpx.Client(
        transport=httpx.MockTransport(lambda request: httpx.Response(200, text=body))
    ) as client:
        if biller == "electroco":
            adapter = ElectroCoAdapter(
                "http://mock", signing_secret="test-secret", client=client
            )
        elif biller == "topupnet":
            adapter = TopUpNetAdapter(
                "http://mock", "http://app/callback", client=client
            )
        else:
            adapter = AquaCoAdapter("http://mock/soap", client=client)

        assert (
            adapter.pay("PAY-123", "REFERENCE", Decimal("25.00")).outcome
            is BillerOutcome.TIMEOUT
        )
        assert adapter.query("PAY-123").outcome is BillerOutcome.TIMEOUT


def test_electroco_invalid_inquiry_is_unavailable():
    with httpx.Client(
        transport=httpx.MockTransport(
            lambda request: httpx.Response(200, json={"billAmountPiasters": 12.9})
        )
    ) as client:
        adapter = ElectroCoAdapter(
            "http://mock", signing_secret="test-secret", client=client
        )
        with pytest.raises(BillerUnavailableError):
            adapter.inquire("METER-123")


@pytest.mark.parametrize("biller", ["electroco", "topupnet", "aquaco"])
def test_query_auth_or_gateway_error_does_not_refund_unknown_payment(biller):
    with httpx.Client(
        transport=httpx.MockTransport(
            lambda request: httpx.Response(401, text="Unauthorized")
        )
    ) as client:
        if biller == "electroco":
            adapter = ElectroCoAdapter(
                "http://mock", signing_secret="test-secret", client=client
            )
        elif biller == "topupnet":
            adapter = TopUpNetAdapter(
                "http://mock", "http://app/callback", client=client
            )
        else:
            adapter = AquaCoAdapter("http://mock/soap", client=client)
        assert adapter.query("PAY-123").outcome is BillerOutcome.TIMEOUT


@pytest.mark.parametrize("biller", ["electroco", "topupnet", "aquaco"])
def test_ambiguous_gateway_failure_keeps_payment_unknown(biller):
    with httpx.Client(
        transport=httpx.MockTransport(
            lambda request: httpx.Response(502, text="Bad gateway")
        )
    ) as client:
        if biller == "electroco":
            adapter = ElectroCoAdapter(
                "http://mock", signing_secret="test-secret", client=client
            )
        elif biller == "topupnet":
            adapter = TopUpNetAdapter(
                "http://mock", "http://app/callback", client=client
            )
        else:
            adapter = AquaCoAdapter("http://mock/soap", client=client)
        assert (
            adapter.pay("PAY-123", "REFERENCE", Decimal("25.00")).outcome
            is BillerOutcome.TIMEOUT
        )
