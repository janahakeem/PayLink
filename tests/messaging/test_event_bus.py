from datetime import datetime
from types import SimpleNamespace

import pytest
from pika.exceptions import AMQPConnectionError

from app.common.domain.clock import CAIRO_TZ, NaiveDatetimeError
from app.messaging.domain.events import DomainEvent, InMemoryEventBus
from app.messaging.rabbitmq import RabbitMQEventBus


class FakeChannel:
    def __init__(self, fail_publish_once: bool = False) -> None:
        self.exchanges = []
        self.queues = []
        self.bindings = []
        self.qos = []
        self.published = []
        self.acked = []
        self.nacked = []
        self.closed = False
        self.consumed = []
        self._fail_publish_once = fail_publish_once

    def exchange_declare(self, **kwargs):
        self.exchanges.append(kwargs)

    def queue_declare(self, **kwargs):
        self.queues.append(kwargs)

    def queue_bind(self, **kwargs):
        self.bindings.append(kwargs)

    def basic_qos(self, **kwargs):
        self.qos.append(kwargs)

    def basic_publish(self, **kwargs):
        if self._fail_publish_once:
            self._fail_publish_once = False
            raise AMQPConnectionError("dropped")
        self.published.append(kwargs)

    def basic_consume(self, queue, on_message_callback):
        self.consumed.append((queue, on_message_callback))

    def start_consuming(self):
        return None

    def basic_ack(self, delivery_tag):
        self.acked.append(delivery_tag)

    def basic_nack(self, delivery_tag, requeue=True):
        self.nacked.append((delivery_tag, requeue))

    def close(self):
        self.closed = True


class FakeConnection:
    def __init__(self, channel: FakeChannel) -> None:
        self._channel = channel
        self.is_closed = False

    def channel(self):
        return self._channel

    def close(self):
        self.is_closed = True


def test_domain_event_roundtrip_json():
    now = datetime(2026, 12, 11, 14, 0, tzinfo=CAIRO_TZ)
    event = DomainEvent.create(
        "payment.finished",
        {"payment_id": "p-1", "amount": "350.00"},
        occurred_at=now,
        event_id="evt-1",
    )

    decoded = DomainEvent.from_json(event.to_json().encode("utf-8"))

    assert decoded == event


def test_domain_event_rejects_invalid_fields():
    now = datetime(2026, 12, 11, 14, 0, tzinfo=CAIRO_TZ)
    with pytest.raises(ValueError):
        DomainEvent("", "payment.finished", {}, now)
    with pytest.raises(ValueError):
        DomainEvent("e-1", "", {}, now)
    with pytest.raises(NaiveDatetimeError):
        DomainEvent("e-1", "payment.finished", {}, datetime(2026, 12, 11, 14, 0))


def test_in_memory_event_bus_deferred_drain():
    bus = InMemoryEventBus(auto_dispatch=False)
    received = []
    bus.subscribe("payment.finished", received.append)

    event = DomainEvent.create("payment.finished", {"payment_id": "p-1"})
    bus.publish(event)

    assert len(bus.published) == 1
    assert received == []

    count = bus.drain()

    assert count == 1
    assert received == [event]


def test_rabbitmq_bus_publishes_persistent_message_and_reconnects_once():
    ch1 = FakeChannel(fail_publish_once=True)
    ch2 = FakeChannel()
    connections = iter([FakeConnection(ch1), FakeConnection(ch2)])
    bus = RabbitMQEventBus(connection_factory=lambda: next(connections))

    event = DomainEvent.create("payment.finished", {"payment_id": "p-1"})
    bus.publish(event)

    assert len(ch2.published) == 1
    msg = ch2.published[0]
    assert msg["exchange"] == "paylink.events"
    assert msg["routing_key"] == "payment.finished"
    assert msg["properties"].delivery_mode == 2
    assert DomainEvent.from_json(msg["body"]) == event


def test_rabbitmq_bus_consume_and_delivery_acks_and_nacks():
    channel = FakeChannel()
    conn = FakeConnection(channel)
    bus = RabbitMQEventBus(connection_factory=lambda: conn)
    seen = []

    bus.consume("paylink.notifications", ["payment.finished"], seen.append)

    assert channel.queues == [{"queue": "paylink.notifications", "durable": True}]
    assert channel.bindings == [
        {
            "exchange": "paylink.events",
            "queue": "paylink.notifications",
            "routing_key": "payment.finished",
        }
    ]
    assert conn.is_closed

    _, callback = channel.consumed[0]
    good = DomainEvent.create("payment.finished", {"payment_id": "p-1"})
    callback(channel, SimpleNamespace(delivery_tag=1), None, good.to_json().encode("utf-8"))
    assert seen == [good]
    assert channel.acked == [1]

    # Malformed payload is discarded (requeue=False)
    callback(channel, SimpleNamespace(delivery_tag=2), None, b"not-json")
    assert channel.nacked == [(2, False)]

    # Transient handler failure is requeued (requeue=True)
    def failing(_event):
        raise RuntimeError("db down")

    bus.handle_delivery(channel, 3, good.to_json().encode("utf-8"), failing)
    assert channel.nacked[-1] == (3, True)
