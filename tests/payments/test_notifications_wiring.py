"""Tests for wiring real event-publishing notifications into POST /payments and RecoveryService."""

from datetime import datetime, timedelta
from decimal import Decimal
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.payments.router as payments_router
from app.accounts_wallet.models import AuditLog, User, Wallet
from app.billers.models import Biller, BillerService
from app.common.deps import get_event_publisher, get_session_factory
from app.common.domain.clock import CAIRO_TZ
from app.fees.models import FeePromotion, FeeRule
from app.fees.store import SqlFeeConfigStore
from app.main import app
from app.messaging.domain.events import (
    PAYMENT_FINISHED_EVENT,
    DomainEvent,
    InMemoryEventBus,
)
from app.payments.adapters.notifier import EventPublishingPaymentNotifier
from app.payments.deps import get_biller_port
from app.payments.domain.idempotency import PaymentService
from app.payments.domain.lifecycle import PaymentStatus
from app.payments.domain.ports import (
    BillerOutcome,
    FinalOutcome,
    PaymentRecord,
    PaymentRequest,
    UnknownItem,
)
from app.payments.domain.recovery import RecoveryService
from app.payments.models import Payment, PaymentStateChange
from app.payments.store import SqlIdempotencyStore
from tests.payments.fakes import (
    FakeBiller,
    FakeIdempotencyStore,
    FakeNotifier,
    FakeWallet,
)

T0 = datetime(2026, 12, 10, 10, 0, 0, tzinfo=CAIRO_TZ)


@compiles(PG_UUID, "sqlite")
def _compile_pg_uuid_sqlite(type_, compiler, **kw):
    return "CHAR(36)"


@compiles(JSONB, "sqlite")
def _compile_jsonb_sqlite(type_, compiler, **kw):
    return "TEXT"


class SqlitePaymentStore:
    """Minimal SQLite-backed IdempotencyStore for exercising POST /api/v1/payments."""

    def __init__(self, session_factory) -> None:
        self._session_factory = session_factory

    def get_or_reserve(
        self, request: PaymentRequest, payment_id: UUID
    ) -> tuple[bool, PaymentRecord]:
        with self._session_factory() as session:
            existing = session.execute(
                select(Payment).where(
                    Payment.wallet_id == request.wallet_id,
                    Payment.idempotency_key == request.idempotency_key,
                )
            ).scalar_one_or_none()
            if existing is not None:
                fp = (
                    existing.wallet_id,
                    existing.bill_reference,
                    existing.amount,
                    existing.service_fee,
                )
                return False, PaymentRecord(
                    existing.payment_id, fp, PaymentStatus(existing.status)
                )

            session.add(
                Payment(
                    payment_id=payment_id,
                    wallet_id=request.wallet_id,
                    agent_id=request.agent_id,
                    idempotency_key=request.idempotency_key,
                    bill_reference=request.bill_reference,
                    amount=request.amount,
                    service_fee=request.fee,
                    total_amount=request.total,
                    status=PaymentStatus.INITIATED.value,
                )
            )
            session.commit()
            return True, PaymentRecord(
                payment_id, request.fingerprint(), PaymentStatus.INITIATED
            )

    def save_status(self, payment_id: UUID, status: PaymentStatus) -> None:
        with self._session_factory() as session:
            row = session.get(Payment, payment_id)
            row.status = status.value
            session.commit()

    def mark_unknown(self, payment_id: UUID, at: datetime) -> None:
        with self._session_factory() as session:
            row = session.get(Payment, payment_id)
            row.status = PaymentStatus.UNKNOWN.value
            row.unknown_since = at
            session.commit()

    def list_unknown(self) -> list[UnknownItem]:
        return []

    def save_retry(self, payment_id: UUID, retry_count: int) -> None:
        pass


class FailingPublisher:
    def publish(self, event: DomainEvent) -> None:
        raise RuntimeError("RabbitMQ broker unreachable")


class FailingNotifier:
    def payment_finished(
        self, customer_id, payment_id, outcome, amount, reason
    ) -> None:
        raise RuntimeError("notifier exploded")


@pytest.fixture
def payment_api_env(monkeypatch):
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    for table in (
        User.__table__,
        Wallet.__table__,
        Biller.__table__,
        BillerService.__table__,
        AuditLog.__table__,
        FeeRule.__table__,
        FeePromotion.__table__,
        Payment.__table__,
        PaymentStateChange.__table__,
    ):
        table.create(engine)
    factory = sessionmaker(bind=engine)
    SqlFeeConfigStore(factory).upsert_rule(
        "ElectroCo", "electricity", "fixed", Decimal("2.50")
    )

    wallet = FakeWallet(Decimal("10000.00"))
    bus = InMemoryEventBus(auto_dispatch=False)
    biller = FakeBiller(BillerOutcome.CONFIRMED)

    def _build_service(biller_port, clock=None, session_factory=None, engine=None):
        return PaymentService(
            store=SqlitePaymentStore(session_factory or factory),
            wallet=wallet,
            biller=biller_port,
            clock=clock or (lambda: T0),
        )

    monkeypatch.setattr(payments_router, "build_payment_service", _build_service)
    app.dependency_overrides[get_session_factory] = lambda: factory
    app.dependency_overrides[get_biller_port] = lambda: biller
    app.dependency_overrides[get_event_publisher] = lambda: bus

    client = TestClient(app)
    yield client, factory, bus, biller
    app.dependency_overrides.clear()
    engine.dispose()


def _seed_customer_wallet(factory):
    customer_id, wallet_id = uuid4(), uuid4()
    with factory() as session:
        session.add(
            User(
                user_id=customer_id,
                full_name="Test Customer",
                phone_number="01000000001",
                national_id="29901010000001",
                password_hash="hash",
                role="CUSTOMER",
            )
        )
        session.add(Wallet(wallet_id=wallet_id, user_id=customer_id))
        session.commit()
    return customer_id, wallet_id


def test_post_payments_publishes_payment_finished_on_completion(payment_api_env):
    client, factory, bus, _ = payment_api_env
    customer_id, wallet_id = _seed_customer_wallet(factory)

    resp = client.post(
        "/api/v1/payments",
        json={
            "wallet_id": str(wallet_id),
            "customer_id": str(customer_id),
            "biller_code": "ElectroCo",
            "bill_reference": "METER-100",
            "amount": "350.00",
        },
        headers={"Idempotency-Key": "notif-wire-1"},
    )

    assert resp.status_code == 201
    assert resp.json()["status"] == "COMPLETED"
    assert len(bus.published) == 1
    event = bus.published[0]
    assert event.event_type == PAYMENT_FINISHED_EVENT
    assert event.payload == {
        "event_type": "PAYMENT_COMPLETED",
        "payment_id": resp.json()["payment_id"],
        "user_id": str(customer_id),
        "amount": "350.00",
        "reason": "",
    }


def test_post_payments_publishes_payment_failed_when_refused(payment_api_env):
    client, factory, bus, biller = payment_api_env
    biller.outcome = BillerOutcome.REFUSED
    customer_id, wallet_id = _seed_customer_wallet(factory)

    resp = client.post(
        "/api/v1/payments",
        json={
            "wallet_id": str(wallet_id),
            "customer_id": str(customer_id),
            "biller_code": "ElectroCo",
            "bill_reference": "METER-101",
            "amount": "200.00",
        },
        headers={"Idempotency-Key": "notif-wire-2"},
    )

    assert resp.status_code == 201
    assert resp.json()["status"] == "REFUNDED"
    assert len(bus.published) == 1
    assert bus.published[0].event_type == PAYMENT_FINISHED_EVENT
    assert bus.published[0].payload["event_type"] == "PAYMENT_FAILED"
    assert bus.published[0].payload["user_id"] == str(customer_id)
    assert "biller" in bus.published[0].payload["reason"]


def test_post_payments_publish_error_never_fails_or_changes_status(payment_api_env):
    client, factory, _, _ = payment_api_env
    app.dependency_overrides[get_event_publisher] = lambda: FailingPublisher()
    customer_id, wallet_id = _seed_customer_wallet(factory)

    resp = client.post(
        "/api/v1/payments",
        json={
            "wallet_id": str(wallet_id),
            "customer_id": str(customer_id),
            "biller_code": "ElectroCo",
            "bill_reference": "METER-102",
            "amount": "350.00",
        },
        headers={"Idempotency-Key": "notif-wire-3"},
    )

    assert resp.status_code == 201
    assert resp.json()["status"] == "COMPLETED"
    with factory() as session:
        saved = session.get(Payment, UUID(resp.json()["payment_id"]))
        assert saved is not None
        assert saved.status == "COMPLETED"


def test_post_payments_unknown_does_not_publish_notification(payment_api_env):
    client, factory, bus, biller = payment_api_env
    biller.outcome = BillerOutcome.TIMEOUT
    customer_id, wallet_id = _seed_customer_wallet(factory)

    resp = client.post(
        "/api/v1/payments",
        json={
            "wallet_id": str(wallet_id),
            "customer_id": str(customer_id),
            "biller_code": "ElectroCo",
            "bill_reference": "METER-103",
            "amount": "350.00",
        },
        headers={"Idempotency-Key": "notif-wire-4"},
    )

    assert resp.status_code == 201
    assert resp.json()["status"] == "UNKNOWN"
    assert bus.published == []


def test_recovery_sends_exactly_one_notification_on_completion():
    wallet = FakeWallet(Decimal("10000.00"))
    store = FakeIdempotencyStore()
    biller = FakeBiller(BillerOutcome.TIMEOUT)
    notifier = FakeNotifier()
    payment_service = PaymentService(
        store=store, wallet=wallet, biller=biller, clock=lambda: T0
    )
    recovery = RecoveryService(
        store=store, wallet=wallet, biller=biller, notifier=notifier
    )

    result = payment_service.submit(
        PaymentRequest(
            wallet_id=uuid4(),
            bill_reference="ELEC-1",
            amount=Decimal("350.00"),
            fee=Decimal("2.50"),
            idempotency_key="rec-notif-1",
        )
    )
    assert result.status is PaymentStatus.UNKNOWN
    assert notifier.sent == []

    biller.query_answers = [BillerOutcome.CONFIRMED]
    checked = recovery.run_due(T0 + timedelta(minutes=1))
    assert checked == 1
    assert store.current_status(result.payment_id) is PaymentStatus.COMPLETED
    assert len(notifier.sent) == 1
    _, notified_payment_id, outcome, amount, _ = notifier.sent[0]
    assert notified_payment_id == result.payment_id
    assert outcome is FinalOutcome.COMPLETED
    assert amount == Decimal("350.00")

    # Calling recovery again never notifies a second time.
    assert recovery.run_due(T0 + timedelta(minutes=5)) == 0
    assert len(notifier.sent) == 1


def test_recovery_sends_exactly_one_notification_on_failure():
    wallet = FakeWallet(Decimal("10000.00"))
    store = FakeIdempotencyStore()
    biller = FakeBiller(BillerOutcome.TIMEOUT)
    notifier = FakeNotifier()
    payment_service = PaymentService(
        store=store, wallet=wallet, biller=biller, clock=lambda: T0
    )
    recovery = RecoveryService(
        store=store, wallet=wallet, biller=biller, notifier=notifier
    )

    result = payment_service.submit(
        PaymentRequest(
            wallet_id=uuid4(),
            bill_reference="ELEC-2",
            amount=Decimal("350.00"),
            fee=Decimal("2.50"),
            idempotency_key="rec-notif-2",
        )
    )
    biller.query_answers = [BillerOutcome.REFUSED]
    checked = recovery.run_due(T0 + timedelta(minutes=1))

    assert checked == 1
    assert store.current_status(result.payment_id) is PaymentStatus.REFUNDED
    assert len(notifier.sent) == 1
    _, notified_payment_id, outcome, amount, reason = notifier.sent[0]
    assert notified_payment_id == result.payment_id
    assert outcome is FinalOutcome.FAILED
    assert amount == Decimal("350.00")
    assert "biller" in reason

    assert recovery.run_due(T0 + timedelta(minutes=5)) == 0
    assert len(notifier.sent) == 1


def test_recovery_timeout_and_publish_error_behaviour():
    wallet = FakeWallet(Decimal("10000.00"))
    store = FakeIdempotencyStore()
    biller = FakeBiller(BillerOutcome.TIMEOUT)
    payment_service = PaymentService(
        store=store, wallet=wallet, biller=biller, clock=lambda: T0
    )
    recovery = RecoveryService(
        store=store,
        wallet=wallet,
        biller=biller,
        notifier=EventPublishingPaymentNotifier(FailingPublisher(), clock=lambda: T0),
    )

    result = payment_service.submit(
        PaymentRequest(
            wallet_id=uuid4(),
            bill_reference="ELEC-3",
            amount=Decimal("350.00"),
            fee=Decimal("2.50"),
            idempotency_key="rec-notif-3",
        )
    )

    biller.query_answers = [BillerOutcome.TIMEOUT, BillerOutcome.CONFIRMED]
    assert recovery.run_due(T0 + timedelta(minutes=1)) == 1
    assert store.current_status(result.payment_id) is PaymentStatus.UNKNOWN

    # Even if EventPublishingPaymentNotifier fails to publish, payment completes cleanly.
    assert recovery.run_due(T0 + timedelta(minutes=5)) == 1
    assert store.current_status(result.payment_id) is PaymentStatus.COMPLETED


def test_recovery_notifier_exception_never_aborts_completion():
    wallet = FakeWallet(Decimal("10000.00"))
    store = FakeIdempotencyStore()
    biller = FakeBiller(BillerOutcome.TIMEOUT)
    payment_service = PaymentService(
        store=store, wallet=wallet, biller=biller, clock=lambda: T0
    )
    recovery = RecoveryService(
        store=store, wallet=wallet, biller=biller, notifier=FailingNotifier()
    )

    result = payment_service.submit(
        PaymentRequest(
            wallet_id=uuid4(),
            bill_reference="ELEC-4",
            amount=Decimal("350.00"),
            fee=Decimal("2.50"),
            idempotency_key="rec-notif-4",
        )
    )
    biller.query_answers = [BillerOutcome.CONFIRMED]
    assert recovery.run_due(T0 + timedelta(minutes=1)) == 1
    assert store.current_status(result.payment_id) is PaymentStatus.COMPLETED


def test_sql_store_list_unknown_supplies_wallet_owner_as_customer_id(payment_api_env):
    _, factory, _, _ = payment_api_env
    user_id = uuid4()
    wallet_id = uuid4()
    payment_id = uuid4()
    with factory() as session:
        session.add(
            User(
                user_id=user_id,
                full_name="Test Customer",
                phone_number="01000000001",
                national_id="29901010000001",
                password_hash="hash",
                role="CUSTOMER",
            )
        )
        session.add(Wallet(wallet_id=wallet_id, user_id=user_id))
        session.add(
            Payment(
                payment_id=payment_id,
                wallet_id=wallet_id,
                idempotency_key="sql-unknown-1",
                bill_reference="METER-999",
                amount=Decimal("100.00"),
                service_fee=Decimal("2.50"),
                total_amount=Decimal("102.50"),
                status=PaymentStatus.UNKNOWN.value,
                unknown_since=T0,
            )
        )
        session.commit()

    unknown_items = SqlIdempotencyStore(factory).list_unknown()
    assert len(unknown_items) == 1
    assert unknown_items[0].payment_id == payment_id
    assert unknown_items[0].wallet_id == wallet_id
    assert unknown_items[0].customer_id == user_id

