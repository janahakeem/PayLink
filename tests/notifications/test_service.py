from datetime import timedelta
from decimal import Decimal

import pytest

from app.notifications.domain.dispatcher import NotificationDispatcher, RetryPolicy
from app.notifications.domain.notification import Channel
from app.notifications.domain.service import PaymentEvent, PaymentNotificationService


class Recorder:
    def __init__(self):
        self.sent = []

    def send(self, notification):
        self.sent.append(notification)


def build():
    recorder = Recorder()
    dispatcher = NotificationDispatcher(
        {Channel.SMS: recorder, Channel.PUSH: recorder, Channel.EMAIL: recorder},
        RetryPolicy((timedelta(seconds=1),)),
        sleep=lambda _: None,
    )
    ids = iter(f"n-{i}" for i in range(99))
    return PaymentNotificationService(dispatcher, id_factory=lambda: next(ids))


def test_completed_sends_sms_and_push_using_template():
    service = build()
    result = service.notify(
        PaymentEvent("PAYMENT_COMPLETED", "p-1", "u-1", Decimal("352.50"))
    )
    assert {n.channel for n in result} == {Channel.SMS, Channel.PUSH}
    assert all(
        "352.50" in n.message and "completed" in n.message.lower() for n in result
    )


def test_failed_message_contains_clear_reason():
    service = build()
    result = service.notify(
        PaymentEvent(
            "PAYMENT_FAILED",
            "p-1",
            "u-1",
            Decimal("352.50"),
            reason="Biller refused the payment",
        )
    )
    assert all("Biller refused the payment" in n.message for n in result)


def test_unknown_event_type_is_rejected():
    service = build()
    with pytest.raises(ValueError):
        service.notify(PaymentEvent("SOMETHING_ELSE", "p-1", "u-1", Decimal("1.00")))
