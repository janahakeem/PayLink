"""Dependencies for the payment endpoints.

get_biller_port returns 503 until member 3's adapter exists. Tests replace it.
"""

from fastapi import Depends, HTTPException, status

from app.common.deps import get_event_publisher
from app.messaging.domain.events import EventPublisher
from app.payments.adapters.notifier import EventPublishingPaymentNotifier


def get_biller_port():
    raise HTTPException(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        detail="Biller integration is not available yet",
    )


def get_payment_notifier(
    publisher: EventPublisher = Depends(get_event_publisher),
) -> EventPublishingPaymentNotifier:
    return EventPublishingPaymentNotifier(publisher)