from dataclasses import dataclass
from enum import Enum


class Channel(str, Enum):
    SMS = "SMS"
    EMAIL = "EMAIL"
    PUSH = "PUSH"


class DeliveryStatus(str, Enum):
    PENDING = "PENDING"
    DELIVERED = "DELIVERED"
    UNDELIVERED = "UNDELIVERED"


@dataclass
class Notification:
    notification_id: str
    payment_id: str
    user_id: str
    channel: Channel
    event_type: str
    message: str
    status: DeliveryStatus = DeliveryStatus.PENDING
    attempt_count: int = 0
    last_failure_reason: str | None = None

    def _ensure_pending(self) -> None:
        if self.status != DeliveryStatus.PENDING:
            raise ValueError(f"Notification already final: {self.status.value}")

    def record_failed_attempt(self, reason: str) -> None:
        self._ensure_pending()
        self.attempt_count += 1
        self.last_failure_reason = reason

    def mark_delivered(self) -> None:
        self._ensure_pending()
        self.attempt_count += 1
        self.status = DeliveryStatus.DELIVERED

    def mark_undelivered(self) -> None:
        self._ensure_pending()
        self.status = DeliveryStatus.UNDELIVERED
