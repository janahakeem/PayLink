"""Hard Case #5 (brief section 2.7): the SMS provider is down when a payment
completes. The payment still completes; the SMS is retried and finally marked
undelivered."""

from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal

from app.notifications.domain.dispatcher import (
    NotificationDispatcher,
    ProviderError,
    RetryPolicy,
)
from app.notifications.domain.notification import Channel, DeliveryStatus
from app.notifications.domain.service import PaymentEvent, PaymentNotificationService


@dataclass
class FakePayment:  # stand-in until the real Payment module is merged
    payment_id: str
    status: str = "COMPLETED"


class AlwaysDownProvider:
    def __init__(self):
        self.calls = 0

    def send(self, notification):
        self.calls += 1
        raise ProviderError("SMS gateway unreachable")


class WorkingProvider:
    def __init__(self):
        self.sent = []

    def send(self, notification):
        self.sent.append(notification)


def test_sms_outage_does_not_fail_payment_and_ends_undelivered():
    sms, push = AlwaysDownProvider(), WorkingProvider()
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
    ids = iter(f"n-{i}" for i in range(99))
    service = PaymentNotificationService(dispatcher, id_factory=lambda: next(ids))
    payment = FakePayment("p-1")

    result = service.notify(
        PaymentEvent("PAYMENT_COMPLETED", payment.payment_id, "u-1", Decimal("352.50"))
    )

    assert payment.status == "COMPLETED"  # the payment is untouched
    by_channel = {n.channel: n for n in result}
    assert by_channel[Channel.SMS].status == DeliveryStatus.UNDELIVERED
    assert sms.calls == 4  # 1 attempt + 3 retries
    assert by_channel[Channel.PUSH].status == DeliveryStatus.DELIVERED
    assert len(push.sent) == 1
