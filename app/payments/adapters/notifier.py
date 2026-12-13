"""Adapter: builds notifications for a finished payment and hands them to member 4's dispatcher.

Lives outside domain/ because it touches the notification module's runtime objects.
"""

import logging
from collections.abc import Callable
from datetime import datetime
from decimal import Decimal
from uuid import UUID, uuid4

from app.common.domain.clock import CAIRO_TZ
from app.messaging.domain.events import (
    PAYMENT_FINISHED_EVENT,
    DomainEvent,
    EventPublisher,
)
from app.notifications.domain.dispatcher import NotificationDispatcher
from app.notifications.domain.notification import Channel, Notification
from app.payments.domain.ports import FinalOutcome

logger = logging.getLogger(__name__)

_EVENT = {
    FinalOutcome.COMPLETED: "PAYMENT_COMPLETED",
    FinalOutcome.FAILED: "PAYMENT_FAILED",
}

_TEMPLATE = {
    "PAYMENT_COMPLETED": "PayLink: your payment of {amount} EGP was completed.",
    "PAYMENT_FAILED": "PayLink: your payment of {amount} EGP failed. Reason: {reason}.",
}


class DispatchingPaymentNotifier:
    """Satisfies PaymentNotifier. Sends SMS and push through the dispatcher."""

    def __init__(self, dispatcher: NotificationDispatcher) -> None:
        self._dispatcher = dispatcher

    def payment_finished(
        self,
        customer_id: UUID,
        payment_id: UUID,
        outcome: FinalOutcome,
        amount: Decimal,
        reason: str,
    ) -> None:
        event = _EVENT[outcome]
        message = _TEMPLATE[event].format(amount=f"{amount:.2f}", reason=reason or "")
        for channel in (Channel.SMS, Channel.PUSH):
            notification = Notification(
                notification_id=str(uuid4()),
                payment_id=str(payment_id),
                user_id=str(customer_id),
                channel=channel,
                event_type=event,
                message=message,
            )
            self._dispatcher.deliver(notification)


class EventPublishingPaymentNotifier:
    """Async PaymentNotifier adapter that publishes payment.finished events."""

    def __init__(
        self,
        publisher: EventPublisher,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._publisher = publisher
        self._clock = clock or (lambda: datetime.now(CAIRO_TZ))

    def payment_finished(
        self,
        customer_id: UUID,
        payment_id: UUID,
        outcome: FinalOutcome,
        amount: Decimal,
        reason: str,
    ) -> None:
        event_name = _EVENT[outcome]
        event = DomainEvent.create(
            event_type=PAYMENT_FINISHED_EVENT,
            payload={
                "event_type": event_name,
                "payment_id": str(payment_id),
                "user_id": str(customer_id),
                "amount": f"{amount:.2f}",
                "reason": reason or "",
            },
            occurred_at=self._clock(),
        )
        try:
            self._publisher.publish(event)
        except Exception:
            # Broker outages must never abort or fail an already-finished payment.
            logger.exception("Failed to publish %s for payment %s", event_name, payment_id)
