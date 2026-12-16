"""Shared FastAPI dependencies for DB, wallet, event bus, fraud, and admin auth."""

from collections.abc import Callable
from datetime import datetime
from functools import lru_cache
from uuid import UUID

from fastapi import Header, HTTPException, status
from sqlalchemy.orm import sessionmaker

from app.accounts_wallet.domain.service import WalletService
from app.common.db import get_engine
from app.common.db import get_session_factory as _default_session_factory
from app.fraud.domain.service import SqlFraudCheckService
from app.messaging.domain.events import EventPublisher
from app.messaging.rabbitmq import RabbitMQEventBus
from app.payments.domain.idempotency import PaymentService
from app.payments.domain.ports import BillerPort, FraudChecker, WalletPort
from app.payments.store import SqlIdempotencyStore


def get_session_factory() -> sessionmaker:
    return _default_session_factory()


@lru_cache(maxsize=1)
def _default_bus() -> RabbitMQEventBus:
    return RabbitMQEventBus()


def get_event_publisher() -> EventPublisher:
    return _default_bus()


def get_wallet_port() -> WalletPort:
    return WalletService(get_engine())


def get_fraud_checker() -> FraudChecker:
    return SqlFraudCheckService(get_engine())


def build_payment_service(
    biller: BillerPort,
    clock: Callable[[], datetime] | None = None,
    session_factory: sessionmaker | None = None,
    engine=None,
) -> PaymentService:
    factory = session_factory or get_session_factory()
    db_engine = engine or get_engine()
    store = SqlIdempotencyStore(factory)
    wallet = WalletService(db_engine)
    fraud_checker = SqlFraudCheckService(db_engine)
    return PaymentService(
        store=store,
        wallet=wallet,
        biller=biller,
        clock=clock,
        fraud_checker=fraud_checker,
    )

def _parse_actor_uuid(x_actor_id: str | None) -> UUID:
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


def require_admin(
    x_actor_role: str | None = Header(default=None),
    x_actor_id: str | None = Header(default=None),
) -> UUID:
    if (x_actor_role or "").upper() != "ADMIN":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only administrators can modify fee rules or promotions",
        )
    return _parse_actor_uuid(x_actor_id)


def require_support(
    x_actor_role: str | None = Header(default=None),
    x_actor_id: str | None = Header(default=None),
) -> UUID:
    if (x_actor_role or "").upper() != "SUPPORT":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only support employees can perform this action",
        )
    return _parse_actor_uuid(x_actor_id)


def optional_agent(
    x_actor_role: str | None = Header(default=None),
    x_actor_id: str | None = Header(default=None),
) -> UUID | None:
    role = (x_actor_role or "").strip().upper()
    if not role or role == "CUSTOMER":
        return None
    if role != "AGENT":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only customers or agents can initiate bill payments",
        )
    return _parse_actor_uuid(x_actor_id)