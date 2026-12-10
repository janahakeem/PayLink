from dataclasses import dataclass
from decimal import Decimal
from typing import Callable

from app.notifications.domain.dispatcher import NotificationDispatcher
from app.notifications.domain.notification import Channel, Notification

# One template per event type and channel (US-22 N2).
TEMPLATES: dict[tuple[str, Channel], str] = {
    ("PAYMENT_COMPLETED", Channel.SMS): (
        "PayLink: your payment of {amount} EGP was completed."
    ),
    ("PAYMENT_COMPLETED", Channel.PUSH): "Payment of {amount} EGP completed.",
    ("PAYMENT_FAILED", Channel.SMS): (
        "PayLink: your payment of {amount} EGP failed. Reason: {reason}."
    ),
    ("PAYMENT_FAILED", Channel.PUSH): "Payment of {amount} EGP failed: {reason}.",
}


@dataclass(frozen=True)
class PaymentEvent:
    event_type: str
    payment_id: str
    user_id: str
    amount: Decimal
    reason: str = ""


class PaymentNotificationService:
    """Builds notifications for a payment event and delivers each channel
    independently."""

    def __init__(
        self, dispatcher: NotificationDispatcher, id_factory: Callable[[], str]
    ) -> None:
        self._dispatcher = dispatcher
        self._new_id = id_factory

    def notify(self, event: PaymentEvent) -> list[Notification]:
        channels = [c for (e, c) in TEMPLATES if e == event.event_type]
        if not channels:
            raise ValueError(f"No templates for event type {event.event_type}")
        notifications = [
            Notification(
                notification_id=self._new_id(),
                payment_id=event.payment_id,
                user_id=event.user_id,
                channel=channel,
                event_type=event.event_type,
                message=TEMPLATES[(event.event_type, channel)].format(
                    amount=f"{event.amount:.2f}", reason=event.reason
                ),
            )
            for channel in channels
        ]
        for notification in notifications:
            self._dispatcher.deliver(notification)  # never raises
        return notifications
