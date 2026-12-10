from datetime import timedelta

import pytest

from app.notifications.domain.dispatcher import (
    NotificationDispatcher,
    ProviderError,
    RetryPolicy,
)
from app.notifications.domain.notification import (
    Channel,
    DeliveryStatus,
    Notification,
)

PROD = RetryPolicy(
    delays=(timedelta(seconds=10), timedelta(minutes=1), timedelta(minutes=5))
)
TEST = RetryPolicy(
    delays=(
        timedelta(milliseconds=10),
        timedelta(milliseconds=20),
        timedelta(milliseconds=30),
    )
)


class FakeProvider:
    """Fails the first `fail_times` calls (or every call if always_fail)."""

    def __init__(self, fail_times=0, always_fail=False):
        self.fail_times = fail_times
        self.always_fail = always_fail
        self.calls = 0

    def send(self, notification):
        self.calls += 1
        if self.always_fail or self.calls <= self.fail_times:
            raise ProviderError("provider down")


def make(channel=Channel.SMS):
    return Notification("n-1", "p-1", "u-1", channel, "PAYMENT_COMPLETED", "msg")


def build(provider, policy=PROD):
    sleeps = []
    dispatcher = NotificationDispatcher(
        {Channel.SMS: provider}, policy, sleep=sleeps.append
    )
    return dispatcher, sleeps


def test_retry_policy_exposes_max_retries():
    assert PROD.max_retries == 3


def test_retry_policy_rejects_empty_or_negative_delays():
    with pytest.raises(ValueError):
        RetryPolicy(delays=())
    with pytest.raises(ValueError):
        RetryPolicy(delays=(timedelta(seconds=-1),))


def test_success_first_try_is_delivered_without_sleeping():
    provider = FakeProvider()
    dispatcher, sleeps = build(provider)
    n = make()
    dispatcher.deliver(n)
    assert n.status == DeliveryStatus.DELIVERED
    assert provider.calls == 1
    assert sleeps == []


def test_success_on_retry_stops_further_retries():
    provider = FakeProvider(fail_times=1)
    dispatcher, sleeps = build(provider)
    n = make()
    dispatcher.deliver(n)
    assert n.status == DeliveryStatus.DELIVERED
    assert provider.calls == 2
    assert sleeps == [timedelta(seconds=10)]


def test_permanent_failure_makes_4_calls_then_undelivered():
    provider = FakeProvider(always_fail=True)
    dispatcher, sleeps = build(provider)
    n = make()
    dispatcher.deliver(n)
    assert provider.calls == 4  # 1 attempt + 3 retries (NFR-8)
    assert n.status == DeliveryStatus.UNDELIVERED
    assert sleeps == [
        timedelta(seconds=10),
        timedelta(minutes=1),
        timedelta(minutes=5),
    ]


def test_test_profile_intervals_are_used_without_changing_logic():
    provider = FakeProvider(always_fail=True)
    dispatcher, sleeps = build(provider, TEST)
    dispatcher.deliver(make())
    assert sleeps == [
        timedelta(milliseconds=10),
        timedelta(milliseconds=20),
        timedelta(milliseconds=30),
    ]


def test_channels_are_independent():
    sms = FakeProvider(always_fail=True)
    push = FakeProvider()
    dispatcher = NotificationDispatcher(
        {Channel.SMS: sms, Channel.PUSH: push}, PROD, sleep=lambda _: None
    )
    n_sms, n_push = make(Channel.SMS), make(Channel.PUSH)
    dispatcher.deliver(n_sms)
    dispatcher.deliver(n_push)
    assert n_sms.status == DeliveryStatus.UNDELIVERED
    assert n_push.status == DeliveryStatus.DELIVERED
    assert push.calls == 1


def test_unexpected_provider_exception_never_escapes():
    class Boom:
        def send(self, notification):
            raise RuntimeError("bug in provider client")

    dispatcher = NotificationDispatcher(
        {Channel.SMS: Boom()}, PROD, sleep=lambda _: None
    )
    n = make()
    dispatcher.deliver(n)  # must not raise
    assert n.status == DeliveryStatus.UNDELIVERED


def test_failure_reason_and_attempts_are_recorded():
    provider = FakeProvider(always_fail=True)
    dispatcher, _ = build(provider)
    n = make()
    dispatcher.deliver(n)
    assert n.attempt_count == 4
    assert n.last_failure_reason == "provider down"
