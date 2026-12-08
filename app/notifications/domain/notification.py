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