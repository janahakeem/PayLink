"""Standalone RabbitMQ consumer worker for payment notifications."""

from __future__ import annotations

import logging
import os
from uuid import uuid4

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.messaging.domain.events import PAYMENT_FINISHED_EVENT
from app.messaging.rabbitmq import RabbitMQEventBus
from app.notifications.config import build_retry_policy, load_notification_config
from app.notifications.domain.consumer import NotificationEventHandler
from app.notifications.domain.dispatcher import NotificationDispatcher
from app.notifications.domain.notification import Channel, Notification
from app.notifications.domain.service import PaymentNotificationService
from app.notifications.store import SqlNotificationStore

logger = logging.getLogger(__name__)

NOTIFICATIONS_QUEUE = "paylink.notifications"
DEFAULT_DATABASE_URL = "postgresql+psycopg://paylink:paylink_dev@localhost:5432/paylink"


class LoggingNotificationProvider:
    """Default channel adapter that logs outbound SMS/Push messages."""

    def __init__(self, channel: Channel) -> None:
        self._channel = channel

    def send(self, notification: Notification) -> None:
        logger.info(
            "Delivered %s notification %s for payment %s: %s",
            self._channel.value,
            notification.notification_id,
            notification.payment_id,
            notification.message,
        )


def build_notification_handler(
    database_url: str | None = None, profile: str | None = None
) -> NotificationEventHandler:
    db_url = database_url or os.getenv("DATABASE_URL", DEFAULT_DATABASE_URL)
    retry_profile = profile or os.getenv("NOTIFICATION_PROFILE", "production")

    engine = create_engine(db_url)
    session_factory = sessionmaker(bind=engine)
    store = SqlNotificationStore(session_factory)

    policy = build_retry_policy(load_notification_config(), profile=retry_profile)
    providers = {
        Channel.SMS: LoggingNotificationProvider(Channel.SMS),
        Channel.PUSH: LoggingNotificationProvider(Channel.PUSH),
        Channel.EMAIL: LoggingNotificationProvider(Channel.EMAIL),
    }
    dispatcher = NotificationDispatcher(providers, policy, store=store)
    service = PaymentNotificationService(dispatcher, id_factory=lambda: str(uuid4()))
    return NotificationEventHandler(service)


def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )
    handler = build_notification_handler()
    bus = RabbitMQEventBus()
    # Limitation: production retry delays (10s, 60s, 300s) use blocking time.sleep
    # inside RabbitMQEventBus's BlockingConnection consumer, which may exceed AMQP's
    # default 60s heartbeat if a provider stays down. Use NOTIFICATION_PROFILE=test in demos/CI.
    bus.consume(
        queue_name=NOTIFICATIONS_QUEUE,
        routing_keys=[PAYMENT_FINISHED_EVENT],
        handler=handler,
    )


if __name__ == "__main__":  # pragma: no cover
    main()
