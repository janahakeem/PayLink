import time
from dataclasses import dataclass
from datetime import timedelta
from typing import Callable, Mapping, Protocol

from app.notifications.domain.notification import Channel, Notification


class ProviderError(Exception):
    """Raised by a provider adapter when delivery fails."""


class NotificationProvider(Protocol):
    """Port: one adapter per channel (SMS, email, push) implements this."""

    def send(self, notification: Notification) -> None: ...


class NotificationStore(Protocol):
    """Port for persisting notification delivery outcomes."""

    def save(self, notification: Notification) -> None: ...


@dataclass(frozen=True)
class RetryPolicy:
    """Delays between retries. Comes from config (production or test profile)."""

    delays: tuple[timedelta, ...]

    def __post_init__(self) -> None:
        if not self.delays:
            raise ValueError("At least one retry delay is required")
        if any(delay < timedelta(0) for delay in self.delays):
            raise ValueError("Retry delays cannot be negative")

    @property
    def max_retries(self) -> int:
        return len(self.delays)


class NotificationDispatcher:
    """Sends one notification and retries per policy. Never raises to the caller,
    so a notification problem can never fail a payment."""

    def __init__(
        self,
        providers: Mapping[Channel, NotificationProvider],
        policy: RetryPolicy,
        sleep: Callable[[timedelta], None] | None = None,
        store: NotificationStore | None = None,
    ) -> None:
        self._providers = providers
        self._policy = policy
        # Note: default time.sleep blocks the caller thread; when running inside a
        # pika BlockingConnection worker with production delays (up to 300s), this can
        # exceed RabbitMQ's 60s heartbeat timeout. NOTIFICATION_PROFILE=test avoids it.
        self._sleep = sleep or (lambda delay: time.sleep(delay.total_seconds()))
        self._store = store

    def _persist(self, notification: Notification) -> None:
        if self._store is None:
            return
        try:
            self._store.save(notification)
        except Exception:
            # Persistence errors must never propagate and abort a completed payment.
            return

    def deliver(self, notification: Notification) -> None:
        provider = self._providers[notification.channel]
        retries_used = 0
        while True:
            try:
                provider.send(notification)
            except Exception as error:
                notification.record_failed_attempt(str(error))
                if retries_used >= self._policy.max_retries:
                    notification.mark_undelivered()
                    self._persist(notification)
                    return
                self._sleep(self._policy.delays[retries_used])
                retries_used += 1
            else:
                notification.mark_delivered()
                self._persist(notification)
                return
