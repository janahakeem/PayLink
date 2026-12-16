"""Dependencies for the payment endpoints."""

from fastapi import Depends

from app.biller_integration.domain.gateway import RoutingBillerGateway
from app.common.deps import get_event_publisher
from app.messaging.domain.events import EventPublisher
from app.payments.adapters.notifier import EventPublishingPaymentNotifier


def get_biller_port() -> RoutingBillerGateway:
    return RoutingBillerGateway.from_config()


def get_payment_notifier(
    publisher: EventPublisher = Depends(get_event_publisher),
) -> EventPublishingPaymentNotifier:
    return EventPublishingPaymentNotifier(publisher)
