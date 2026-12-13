"""Domain event consumer for payment notification events."""

from decimal import Decimal

from app.messaging.domain.events import PAYMENT_FINISHED_EVENT, DomainEvent
from app.notifications.domain.notification import Notification
from app.notifications.domain.service import PaymentEvent, PaymentNotificationService


class NotificationEventHandler:
    """Translates payment.finished broker events into notification deliveries."""

    def __init__(self, service: PaymentNotificationService) -> None:
        self._service = service

    def __call__(self, event: DomainEvent) -> list[Notification]:
        if event.event_type != PAYMENT_FINISHED_EVENT:
            raise ValueError(f"Unsupported notification event: {event.event_type}")

        payload = event.payload
        payment_event = PaymentEvent(
            event_type=str(payload["event_type"]),
            payment_id=str(payload["payment_id"]),
            user_id=str(payload["user_id"]),
            amount=Decimal(str(payload["amount"])),
            reason=str(payload.get("reason", "")),
        )
        return self._service.notify(payment_event)
