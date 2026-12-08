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