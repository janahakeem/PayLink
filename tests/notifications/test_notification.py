import pytest
from app.notifications.domain.notification import (
    Channel,
    DeliveryStatus,
    Notification,
)


def make_notification(channel=Channel.SMS):
    return Notification(
        notification_id="n-1",
        payment_id="p-1",
        user_id="u-1",
        channel=channel,
        event_type="PAYMENT_COMPLETED",
        message="Your payment of 352.50 EGP was completed.",
    )


def test_new_notification_is_pending_with_zero_attempts():
    n = make_notification()
    assert n.status == DeliveryStatus.PENDING
    assert n.attempt_count == 0


def test_recording_a_failed_attempt_increments_count_and_keeps_pending():
    n = make_notification()
    n.record_failed_attempt("provider down")
    assert n.attempt_count == 1
    assert n.status == DeliveryStatus.PENDING
    assert n.last_failure_reason == "provider down"


def test_mark_delivered_counts_the_successful_attempt():
    n = make_notification()
    n.record_failed_attempt("timeout")
    n.mark_delivered()
    assert n.status == DeliveryStatus.DELIVERED
    assert n.attempt_count == 2


def test_mark_undelivered_sets_final_status():
    n = make_notification()
    n.mark_undelivered()
    assert n.status == DeliveryStatus.UNDELIVERED


def _deliver(n):
    n.mark_delivered()


def _undeliver(n):
    n.mark_undelivered()


@pytest.mark.parametrize("make_final", [_deliver, _undeliver])
def test_final_notification_cannot_change_again(make_final):
    n = make_notification()
    make_final(n)
    with pytest.raises(ValueError):
        n.record_failed_attempt("late failure")
    with pytest.raises(ValueError):
        n.mark_delivered()
    with pytest.raises(ValueError):
        n.mark_undelivered()
