"""Shared FastAPI dependencies for DB, wallet, event bus, and admin auth."""

from functools import lru_cache
from uuid import UUID

from fastapi import Header, HTTPException, status
from sqlalchemy.orm import sessionmaker

from app.accounts_wallet.domain.service import WalletService
from app.common.db import get_engine
from app.common.db import get_session_factory as _default_session_factory
from app.messaging.domain.events import EventPublisher
from app.messaging.rabbitmq import RabbitMQEventBus
from app.payments.domain.ports import WalletPort


def get_session_factory() -> sessionmaker:
    return _default_session_factory()


@lru_cache(maxsize=1)
def _default_bus() -> RabbitMQEventBus:
    return RabbitMQEventBus()


def get_event_publisher() -> EventPublisher:
    return _default_bus()


def get_wallet_port() -> WalletPort:
    return WalletService(get_engine())


def require_admin(
    x_actor_role: str | None = Header(default=None),
    x_actor_id: str | None = Header(default=None),
) -> UUID:
    if (x_actor_role or "").upper() != "ADMIN":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only administrators can modify fee rules or promotions",
        )
    if x_actor_id is None or not x_actor_id.strip():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="X-Actor-Id header is required",
        )
    try:
        return UUID(x_actor_id.strip())
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="X-Actor-Id must be a valid UUID",
        ) from exc
