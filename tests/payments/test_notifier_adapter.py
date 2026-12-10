from decimal import Decimal
from uuid import uuid4

from app.notifications.domain.dispatcher import (
    NotificationDispatcher,
    ProviderError,
    RetryPolicy,
)
from app.notifications.domain.notification import Channel
from app.payments.adapters.notifier import DispatchingPaymentNotifier
from app.payments.domain.ports import FinalOutcome
from datetime import timedelta


class AlwaysFailing:
    def __init__(self):
        self.calls = 0

    def send(self, notification):
        self.calls += 1
        raise ProviderError("down")


class Working:
    def __init__(self):
        self.sent = []

    def send(self, notification):
        self.sent.append(notification)


def build(sms_provider, push_provider):
    providers = {Channel.SMS: sms_provider, Channel.PUSH: push_provider}
    policy = RetryPolicy(delays=(timedelta(0), timedelta(0), timedelta(0)))
    return DispatchingPaymentNotifier(
        NotificationDispatcher(providers, policy, sleep=lambda d: None)
    )


def test_sms_outage_never_raises_and_push_still_delivers():
    sms, push = AlwaysFailing(), Working()
    notifier = build(sms, push)
    notifier.payment_finished(
        uuid4(), uuid4(), FinalOutcome.COMPLETED, Decimal("350.00"), ""
    )
    assert sms.calls == 4  # one attempt plus three retries
    assert len(push.sent) == 1  # independent channel still delivers


def test_failed_payment_message_contains_reason():
    push = Working()
    notifier = build(Working(), push)
    notifier.payment_finished(
        uuid4(),
        uuid4(),
        FinalOutcome.FAILED,
        Decimal("350.00"),
        "the biller did not accept the payment",
    )
    assert "the biller did not accept the payment" in push.sent[0].message
