from datetime import datetime, timedelta
from decimal import Decimal
from uuid import uuid4

import pytest

from app.common.domain.clock import CAIRO_TZ
from app.messaging.domain.events import PAYMENT_FINISHED_EVENT, DomainEvent, InMemoryEventBus
from app.notifications.domain.consumer import NotificationEventHandler
from app.notifications.domain.dispatcher import (
    NotificationDispatcher,
    ProviderError,
    RetryPolicy,
)
from app.notifications.domain.notification import Channel, DeliveryStatus
from app.notifications.domain.service import PaymentNotificationService
from app.payments.adapters.notifier import EventPublishingPaymentNotifier
from app.payments.domain.idempotency import PaymentService
from app.payments.domain.lifecycle import PaymentStatus
from app.payments.domain.pay_bill import PayBillCommand, PayBillService
from app.payments.domain.ports import BillerOutcome, FinalOutcome
from tests.payments.fakes import (
    FakeBiller,
    FakeFeeQuoter,
    FakeIdempotencyStore,
    FakeWallet,
)

PAID_AT = datetime(2026, 12, 11, 12, 0, tzinfo=CAIRO_TZ)


class RecordingProvider:
    def __init__(self, fail: bool = False) -> None:
        self.fail = fail
        self.calls = 0
        self.sent = []

    def send(self, notification) -> None:
        self.calls += 1
        if self.fail:
            raise ProviderError("provider unreachable")
        self.sent.append(notification)


class FailingPublisher:
    def publish(self, event: DomainEvent) -> None:
        raise ConnectionError("broker offline")


def test_payment_completes_without_blocking_on_notification_providers():
    bus = InMemoryEventBus(auto_dispatch=False)
    sms = RecordingProvider(fail=True)
    push = RecordingProvider()
    policy = RetryPolicy(
        (
            timedelta(milliseconds=10),
            timedelta(milliseconds=20),
            timedelta(milliseconds=30),
        )
    )
    dispatcher = NotificationDispatcher(
        {Channel.SMS: sms, Channel.PUSH: push}, policy, sleep=lambda _: None
    )
    ids = iter(f"n-{i}" for i in range(10))
    handler = NotificationEventHandler(
        PaymentNotificationService(dispatcher, id_factory=lambda: next(ids))
    )
    bus.subscribe(PAYMENT_FINISHED_EVENT, handler)

    pay_bill = PayBillService(
        payments=PaymentService(
            store=FakeIdempotencyStore(),
            wallet=FakeWallet(Decimal("1000.00")),
            biller=FakeBiller(BillerOutcome.CONFIRMED),
            clock=lambda: PAID_AT,
        ),
        fees=FakeFeeQuoter(Decimal("2.50")),
        notifier=EventPublishingPaymentNotifier(bus, clock=lambda: PAID_AT),
    )

    result = pay_bill.pay(
        PayBillCommand(
            customer_id=uuid4(),
            wallet_id=uuid4(),
            biller="ElectroCo",
            bill_reference="METER-1",
            amount=Decimal("350.00"),
            idempotency_key="idem-async-1",
            paid_at=PAID_AT,
        )
    )

    assert result.status is PaymentStatus.COMPLETED
    # During the payment request, only an event was queued; providers were not called yet.
    assert len(bus.pending) == 1
    assert sms.calls == 0
    assert len(push.sent) == 0

    # When the notification worker drains the queue, retries run asynchronously.
    bus.drain()
    assert sms.calls == 4  # 1 initial + 3 retries -> UNDELIVERED
    assert len(push.sent) == 1
    assert push.sent[0].status is DeliveryStatus.DELIVERED


def test_broker_outage_does_not_fail_payment_notifier():
    notifier = EventPublishingPaymentNotifier(FailingPublisher(), clock=lambda: PAID_AT)
    notifier.payment_finished(
        uuid4(), uuid4(), FinalOutcome.COMPLETED, Decimal("100.00"), ""
    )


def test_notification_handler_rejects_unexpected_event_type():
    dispatcher = NotificationDispatcher(
        {Channel.SMS: RecordingProvider(), Channel.PUSH: RecordingProvider()},
        RetryPolicy((timedelta(0),)),
        sleep=lambda _: None,
    )
    handler = NotificationEventHandler(
        PaymentNotificationService(dispatcher, id_factory=lambda: "n-1")
    )
    wrong = DomainEvent.create("reconciliation.requested", {})

    with pytest.raises(ValueError, match="Unsupported notification event"):
        handler(wrong)
