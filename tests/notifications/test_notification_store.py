from datetime import timedelta
from uuid import uuid4

import pytest
from sqlalchemy import create_engine
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import sessionmaker

from app.accounts_wallet.models import User, Wallet
from app.notifications.domain.dispatcher import (
    NotificationDispatcher,
    ProviderError,
    RetryPolicy,
)
from app.notifications.domain.notification import Channel, DeliveryStatus, Notification
from app.notifications.models import NotificationRecord
from app.notifications.store import SqlNotificationStore
from app.payments.models import Payment

from app.billers.models import Biller, BillerService
for table in (
    User.__table__,
    Wallet.__table__,
    Biller.__table__,
    BillerService.__table__,
    Payment.__table__,
    NotificationRecord.__table__,
):
    table.create(engine)

    
@compiles(PG_UUID, "sqlite")
def _compile_pg_uuid_sqlite(type_, compiler, **kw):
    return "CHAR(36)"


@pytest.fixture
def notification_store():
    engine = create_engine("sqlite:///:memory:")
    for table in (
        User.__table__,
        Wallet.__table__,
        Payment.__table__,
        NotificationRecord.__table__,
    ):
        table.create(engine)
    session_factory = sessionmaker(bind=engine)
    yield SqlNotificationStore(session_factory)
    engine.dispose()


def test_save_and_list_notifications_for_payment(notification_store):
    payment_id = uuid4()
    user_id = uuid4()

    sms = Notification(
        notification_id=str(uuid4()),
        payment_id=str(payment_id),
        user_id=str(user_id),
        channel=Channel.SMS,
        event_type="PAYMENT_COMPLETED",
        message="PayLink: your payment of 350.00 EGP was completed.",
        status=DeliveryStatus.UNDELIVERED,
        attempt_count=4,
        last_failure_reason="SMS gateway unreachable",
    )
    push = Notification(
        notification_id=str(uuid4()),
        payment_id=str(payment_id),
        user_id=str(user_id),
        channel=Channel.PUSH,
        event_type="PAYMENT_COMPLETED",
        message="Payment of 350.00 EGP completed.",
        status=DeliveryStatus.DELIVERED,
        attempt_count=1,
    )

    notification_store.save(sms)
    notification_store.save(push)

    loaded = notification_store.list_for_payment(payment_id)
    by_channel = {n.channel: n for n in loaded}
    assert set(by_channel) == {Channel.SMS, Channel.PUSH}
    assert by_channel[Channel.SMS].status == DeliveryStatus.UNDELIVERED
    assert by_channel[Channel.SMS].attempt_count == 4
    assert by_channel[Channel.SMS].last_failure_reason == "SMS gateway unreachable"
    assert by_channel[Channel.PUSH].status == DeliveryStatus.DELIVERED
    assert by_channel[Channel.PUSH].attempt_count == 1


def test_dispatcher_persists_final_notification_outcomes(notification_store):
    class FailingSms:
        def send(self, notification):
            raise ProviderError("down")

    class WorkingPush:
        def send(self, notification):
            return None

    payment_id = uuid4()
    user_id = uuid4()
    dispatcher = NotificationDispatcher(
        {Channel.SMS: FailingSms(), Channel.PUSH: WorkingPush()},
        RetryPolicy((timedelta(0), timedelta(0), timedelta(0))),
        sleep=lambda _: None,
        store=notification_store,
    )

    dispatcher.deliver(
        Notification(
            str(uuid4()),
            str(payment_id),
            str(user_id),
            Channel.SMS,
            "PAYMENT_COMPLETED",
            "sms msg",
        )
    )
    dispatcher.deliver(
        Notification(
            str(uuid4()),
            str(payment_id),
            str(user_id),
            Channel.PUSH,
            "PAYMENT_COMPLETED",
            "push msg",
        )
    )

    stored = {n.channel: n for n in notification_store.list_for_payment(payment_id)}
    assert stored[Channel.SMS].status == DeliveryStatus.UNDELIVERED
    assert stored[Channel.SMS].attempt_count == 4
    assert stored[Channel.PUSH].status == DeliveryStatus.DELIVERED


def test_dispatcher_never_raises_if_store_fails():
    class WorkingPush:
        def send(self, notification):
            return None

    class BrokenStore:
        def save(self, notification):
            raise RuntimeError("db unavailable")

    dispatcher = NotificationDispatcher(
        {Channel.PUSH: WorkingPush()},
        RetryPolicy((timedelta(0),)),
        sleep=lambda _: None,
        store=BrokenStore(),
    )
    n = Notification(
        str(uuid4()),
        str(uuid4()),
        str(uuid4()),
        Channel.PUSH,
        "PAYMENT_COMPLETED",
        "push msg",
    )
    dispatcher.deliver(n)  # must not raise
    assert n.status == DeliveryStatus.DELIVERED
