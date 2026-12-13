from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.accounts_wallet.models import User, Wallet
from app.billers.models import Biller, BillerService
from app.common.deps import get_event_publisher, get_session_factory
from app.main import app
from app.messaging.domain.events import PAYMENT_FINISHED_EVENT, InMemoryEventBus
from app.notifications.domain.notification import Channel, DeliveryStatus, Notification
from app.notifications.models import NotificationRecord
from app.notifications.store import SqlNotificationStore
from app.payments.models import Payment


@compiles(PG_UUID, "sqlite")
def _compile_pg_uuid_sqlite(type_, compiler, **kw):
    return "CHAR(36)"


@pytest.fixture
def api_client():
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
        Payment.__table__,
        NotificationRecord.__table__,
    ):
        table.create(engine)
    factory = sessionmaker(bind=engine)
    bus = InMemoryEventBus(auto_dispatch=False)

    app.dependency_overrides[get_session_factory] = lambda: factory
    app.dependency_overrides[get_event_publisher] = lambda: bus
    client = TestClient(app)
    yield client, factory, bus
    app.dependency_overrides.clear()
    engine.dispose()


def test_list_notifications_for_payment_and_user(api_client):
    client, factory, _ = api_client
    store = SqlNotificationStore(factory)
    payment_id = uuid4()
    user_id = uuid4()

    store.save(
        Notification(
            notification_id=str(uuid4()),
            payment_id=str(payment_id),
            user_id=str(user_id),
            channel=Channel.SMS,
            event_type="PAYMENT_COMPLETED",
            message="PayLink: your payment of 350.00 EGP was completed.",
            status=DeliveryStatus.UNDELIVERED,
            attempt_count=4,
            last_failure_reason="SMS down",
        )
    )
    store.save(
        Notification(
            notification_id=str(uuid4()),
            payment_id=str(payment_id),
            user_id=str(user_id),
            channel=Channel.PUSH,
            event_type="PAYMENT_COMPLETED",
            message="Payment of 350.00 EGP completed.",
            status=DeliveryStatus.DELIVERED,
            attempt_count=1,
        )
    )

    by_payment = client.get(f"/api/v1/notifications/payments/{payment_id}")
    assert by_payment.status_code == 200
    assert len(by_payment.json()) == 2

    undelivered = client.get(
        f"/api/v1/notifications/users/{user_id}",
        params={"delivery_status": "UNDELIVERED"},
    )
    assert undelivered.status_code == 200
    assert len(undelivered.json()) == 1
    assert undelivered.json()[0]["channel"] == "SMS"
    assert undelivered.json()[0]["status"] == "UNDELIVERED"


def test_dispatch_notification_queues_event_on_broker(api_client):
    client, _, bus = api_client
    payment_id = str(uuid4())
    user_id = str(uuid4())

    resp = client.post(
        "/api/v1/notifications/dispatch",
        json={
            "payment_id": payment_id,
            "user_id": user_id,
            "event_type": "PAYMENT_COMPLETED",
            "amount": "350.00",
        },
    )

    assert resp.status_code == 202
    assert resp.json()["status"] == "queued"
    assert len(bus.pending) == 1
    assert bus.pending[0].event_type == PAYMENT_FINISHED_EVENT
    assert bus.pending[0].payload["payment_id"] == payment_id
