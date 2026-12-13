"""RabbitMQ (AMQP) adapter implementing EventPublisher and queue consumption."""

from __future__ import annotations

import logging
import os
import threading
import time
from collections.abc import Callable, Sequence
from typing import Any

import pika
from pika.exceptions import AMQPError

from app.messaging.domain.events import DomainEvent, EventHandler

logger = logging.getLogger(__name__)

DEFAULT_RABBITMQ_URL = "amqp://paylink:paylink_dev@localhost:5672/"
EVENTS_EXCHANGE = "paylink.events"


def get_rabbitmq_url() -> str:
    return os.getenv("RABBITMQ_URL", DEFAULT_RABBITMQ_URL)


class RabbitMQEventBus:
    """Publishes and consumes DomainEvents over a durable RabbitMQ topic exchange."""

    def __init__(
        self,
        url: str | None = None,
        exchange_name: str = EVENTS_EXCHANGE,
        connection_factory: Callable[[], Any] | None = None,
    ) -> None:
        self._url = url or get_rabbitmq_url()
        self._exchange = exchange_name
        self._connection_factory = connection_factory or self._default_connection
        self._lock = threading.Lock()
        self._connection: Any | None = None

    def _default_connection(self) -> pika.BlockingConnection:
        return pika.BlockingConnection(pika.URLParameters(self._url))

    def _ensure_connection(self) -> Any:
        if self._connection is None or getattr(self._connection, "is_closed", False):
            self._connection = self._connection_factory()
        return self._connection

    def _declare_exchange(self, channel: Any) -> None:
        channel.exchange_declare(
            exchange=self._exchange, exchange_type="topic", durable=True
        )

    def publish(self, event: DomainEvent) -> None:
        body = event.to_json().encode("utf-8")
        properties = pika.BasicProperties(
            content_type="application/json",
            delivery_mode=2,  # persistent across broker restarts
            message_id=event.event_id,
            type=event.event_type,
        )
        with self._lock:
            for attempt in range(2):
                try:
                    conn = self._ensure_connection()
                    channel = conn.channel()
                    self._declare_exchange(channel)
                    channel.basic_publish(
                        exchange=self._exchange,
                        routing_key=event.event_type,
                        body=body,
                        properties=properties,
                    )
                    channel.close()
                    return
                except AMQPError:
                    self.close()
                    if attempt == 1:
                        raise

    def connect_with_retry(
        self, max_attempts: int = 15, retry_delay: float = 2.0
    ) -> Any:
        last_error: Exception | None = None
        for attempt in range(1, max_attempts + 1):
            try:
                return self._connection_factory()
            except Exception as exc:  # pragma: no cover - network boot path
                last_error = exc
                logger.warning(
                    "Waiting for RabbitMQ (attempt %s/%s): %s",
                    attempt,
                    max_attempts,
                    exc,
                )
                time.sleep(retry_delay)
        raise RuntimeError(
            f"Could not connect to RabbitMQ after {max_attempts} attempts"
        ) from last_error

    def handle_delivery(
        self, channel: Any, delivery_tag: int, body: bytes, handler: EventHandler
    ) -> None:
        """Process one delivered AMQP message and ack/nack appropriately."""
        try:
            event = DomainEvent.from_json(body)
        except (ValueError, KeyError, TypeError):
            logger.exception("Discarding malformed event payload")
            channel.basic_nack(delivery_tag=delivery_tag, requeue=False)
            return

        try:
            handler(event)
        except Exception:
            logger.exception("Handler failed for event %s", event.event_id)
            channel.basic_nack(delivery_tag=delivery_tag, requeue=True)
            return

        channel.basic_ack(delivery_tag=delivery_tag)

    def consume(
        self,
        queue_name: str,
        routing_keys: Sequence[str],
        handler: EventHandler,
        prefetch_count: int = 1,
        max_connect_attempts: int = 15,
        retry_delay: float = 2.0,
    ) -> None:
        conn = self.connect_with_retry(
            max_attempts=max_connect_attempts, retry_delay=retry_delay
        )
        channel = conn.channel()
        self._declare_exchange(channel)
        channel.queue_declare(queue=queue_name, durable=True)
        for key in routing_keys:
            channel.queue_bind(
                exchange=self._exchange, queue=queue_name, routing_key=key
            )
        channel.basic_qos(prefetch_count=prefetch_count)

        def _callback(ch: Any, method: Any, _properties: Any, body: bytes) -> None:
            self.handle_delivery(ch, method.delivery_tag, body, handler)

        channel.basic_consume(queue=queue_name, on_message_callback=_callback)
        logger.info("Consuming queue=%s bindings=%s", queue_name, list(routing_keys))
        try:
            channel.start_consuming()
        finally:
            if not getattr(conn, "is_closed", True):
                conn.close()

    def close(self) -> None:
        if self._connection is not None and not getattr(
            self._connection, "is_closed", True
        ):
            try:
                self._connection.close()
            except Exception:
                pass
        self._connection = None
