from uuid import UUID

from sqlalchemy import select

from app.notifications.domain.notification import Channel, DeliveryStatus, Notification
from app.notifications.models import NotificationRecord


class SqlNotificationStore:
    """SQLAlchemy store for notification delivery records and attempt counts."""

    def __init__(self, session_factory) -> None:
        self._session_factory = session_factory

    def save(self, notification: Notification) -> None:
        notif_id = UUID(notification.notification_id)
        with self._session_factory() as session:
            existing = session.get(NotificationRecord, notif_id)
            if existing is None:
                session.add(
                    NotificationRecord(
                        notification_id=notif_id,
                        payment_id=UUID(notification.payment_id),
                        user_id=UUID(notification.user_id),
                        channel=notification.channel.value,
                        event_type=notification.event_type,
                        message=notification.message,
                        delivery_status=notification.status.value,
                        attempt_count=notification.attempt_count,
                        last_failure_reason=notification.last_failure_reason,
                    )
                )
            else:
                existing.delivery_status = notification.status.value
                existing.attempt_count = notification.attempt_count
                existing.last_failure_reason = notification.last_failure_reason
            session.commit()

    def list_for_payment(self, payment_id: UUID) -> list[Notification]:
        with self._session_factory() as session:
            rows = (
                session.execute(
                    select(NotificationRecord)
                    .where(NotificationRecord.payment_id == payment_id)
                    .order_by(NotificationRecord.created_at)
                )
                .scalars()
                .all()
            )
        return [
            self._to_domain(row)
            for row in rows
        ]

    def list_for_user(
        self, user_id: UUID, status: str | None = None
    ) -> list[Notification]:
        query = (
            select(NotificationRecord)
            .where(NotificationRecord.user_id == user_id)
            .order_by(NotificationRecord.created_at.desc())
        )
        if status is not None:
            query = query.where(NotificationRecord.delivery_status == status)
        with self._session_factory() as session:
            rows = session.execute(query).scalars().all()
        return [self._to_domain(row) for row in rows]

    @staticmethod
    def _to_domain(row: NotificationRecord) -> Notification:
        return Notification(
            notification_id=str(row.notification_id),
            payment_id=str(row.payment_id),
            user_id=str(row.user_id),
            channel=Channel(row.channel),
            event_type=row.event_type,
            message=row.message,
            status=DeliveryStatus(row.delivery_status),
            attempt_count=row.attempt_count,
            last_failure_reason=row.last_failure_reason,
        )
