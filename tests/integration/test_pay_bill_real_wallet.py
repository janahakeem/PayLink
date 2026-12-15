from datetime import datetime
from decimal import Decimal
from uuid import uuid4

from app.common.domain.clock import CAIRO_TZ
from app.fraud.domain.service import SqlFraudCheckService
from app.payments.domain.idempotency import PaymentService
from app.payments.domain.lifecycle import PaymentStatus
from app.payments.domain.ports import BillerOutcome, PaymentRequest
from app.payments.store import SqlIdempotencyStore
from tests.payments.fakes import FakeBiller

PAID_AT = datetime(2026, 12, 10, 10, 0, tzinfo=CAIRO_TZ)


def service_for(engine, session_factory, wallet_service, outcome):
    return PaymentService(
        store=SqlIdempotencyStore(session_factory),
        wallet=wallet_service,
        biller=FakeBiller(outcome),
        fraud_checker=SqlFraudCheckService(engine),
        clock=lambda: PAID_AT,
    )


def request_for(wallet_id):
    return PaymentRequest(
        wallet_id=wallet_id,
        bill_reference="METER-1",
        amount=Decimal("350.00"),
        fee=Decimal("2.50"),
        idempotency_key=str(uuid4()),
    )


def test_real_wallet_refuses_short_balance_as_rejected(
    engine, session_factory, wallet_service, make_wallet
):
    wallet_id = make_wallet(available=Decimal("100.00"))
    result = service_for(
        engine, session_factory, wallet_service, BillerOutcome.CONFIRMED
    ).submit(request_for(wallet_id))
    assert result.status is PaymentStatus.REJECTED
    assert wallet_service.get_balance(wallet_id) == {
        "available": Decimal("100.00"),
        "held": Decimal("0.00"),
    }


def test_real_hold_moves_money_and_unanswered_biller_keeps_it_held(
    engine, session_factory, wallet_service, make_wallet
):
    wallet_id = make_wallet(available=Decimal("500.00"))
    result = service_for(
        engine, session_factory, wallet_service, BillerOutcome.TIMEOUT
    ).submit(request_for(wallet_id))
    assert result.status is PaymentStatus.UNKNOWN
    assert wallet_service.get_balance(wallet_id) == {
        "available": Decimal("147.50"),
        "held": Decimal("352.50"),
    }


def test_confirmed_payment_captures_the_hold(
    engine, session_factory, wallet_service, make_wallet
):
    wallet_id = make_wallet(available=Decimal("500.00"))
    result = service_for(
        engine, session_factory, wallet_service, BillerOutcome.CONFIRMED
    ).submit(request_for(wallet_id))
    assert result.status is PaymentStatus.COMPLETED
    assert wallet_service.get_balance(wallet_id) == {
        "available": Decimal("147.50"),
        "held": Decimal("0.00"),
    }


def test_refused_payment_releases_hold(
    engine, session_factory, wallet_service, make_wallet
):
    wallet_id = make_wallet(available=Decimal("500.00"))
    service_for(
        engine, session_factory, wallet_service, BillerOutcome.REFUSED
    ).submit(request_for(wallet_id))
    assert wallet_service.get_balance(wallet_id) == {
        "available": Decimal("500.00"),
        "held": Decimal("0.00"),
    }