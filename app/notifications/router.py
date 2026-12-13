"""FastAPI endpoints for viewing and dispatching payment notifications."""

from decimal import Decimal
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import sessionmaker

from app.common.deps import get_event_publisher, get_session_factory
from app.messaging.domain.events import (
    PAYMENT_FINISHED_EVENT,
    DomainEvent,
    EventPublisher,
)
from app.notifications.domain.notification import DeliveryStatus, Notification
from app.notifications.store import SqlNotificationStore

router = APIRouter(prefix="/api/v1/notifications", tags=["Notifications"])


class NotificationResponse(BaseModel):
    notification_id: str
    payment_id: str
    user_id: str
    channel: str
    event_type: str
    message: str
    status: str
    attempt_count: int
    last_failure_reason: str | None = None

    @classmethod
    def from_domain(cls, item: Notification) -> "NotificationResponse":
        return cls(
            notification_id=item.notification_id,
            payment_id=item.payment_id,
            user_id=item.user_id,
            channel=item.channel.value,
            event_type=item.event_type,
            message=item.message,
            status=item.status.value,
            attempt_count=item.attempt_count,
            last_failure_reason=item.last_failure_reason,
        )


class NotificationDispatchRequest(BaseModel):
    payment_id: UUID
    user_id: UUID
    event_type: Literal["PAYMENT_COMPLETED", "PAYMENT_FAILED"]
    amount: Decimal = Field(..., gt=Decimal("0"))
    reason: str = ""


@router.get("/payments/{payment_id}", response_model=list[NotificationResponse])
def list_payment_notifications(
    payment_id: UUID,
    session_factory: sessionmaker = Depends(get_session_factory),
) -> list[NotificationResponse]:
    items = SqlNotificationStore(session_factory).list_for_payment(payment_id)
    return [NotificationResponse.from_domain(item) for item in items]


@router.get("/users/{user_id}", response_model=list[NotificationResponse])
def list_user_notifications(
    user_id: UUID,
    delivery_status: DeliveryStatus | None = None,
    session_factory: sessionmaker = Depends(get_session_factory),
) -> list[NotificationResponse]:
    items = SqlNotificationStore(session_factory).list_for_user(
        user_id, status=delivery_status.value if delivery_status else None
    )
    return [NotificationResponse.from_domain(item) for item in items]


@router.post("/dispatch", status_code=status.HTTP_202_ACCEPTED)
def dispatch_notification_event(
    body: NotificationDispatchRequest,
    publisher: EventPublisher = Depends(get_event_publisher),
) -> dict:
    event = DomainEvent.create(
        event_type=PAYMENT_FINISHED_EVENT,
        payload={
            "event_type": body.event_type,
            "payment_id": str(body.payment_id),
            "user_id": str(body.user_id),
            "amount": f"{body.amount:.2f}",
            "reason": body.reason,
        },
    )
    publisher.publish(event)
    return {"event_id": event.event_id, "status": "queued"}
