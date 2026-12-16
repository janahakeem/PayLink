"""Payment endpoints: pay a bill, support search and history, refund requests.

Covers FR-9, FR-18, FR-20 and FR-27. Customer identity comes from the request body
until the team agrees an authentication method (recorded as a gap in the ADR).
"""

from datetime import datetime
from decimal import Decimal
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Response, status
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import sessionmaker

from app.accounts_wallet.models import User, Wallet
from app.common.db import get_engine
from app.common.deps import (
    build_payment_service,
    get_session_factory,
    get_wallet_port,
    optional_agent,
    require_support,
)
from app.common.domain.clock import CAIRO_TZ
from app.fees.domain.payout import CommissionPayoutService
from app.fees.store import SqlFeeConfigStore
from app.payments.deps import get_biller_port, get_payment_notifier
from app.payments.domain.limits import SinglePaymentLimitExceeded, check_single_payment
from app.payments.domain.pay_bill import PayBillCommand, PayBillService
from app.payments.domain.ports import IdempotencyConflict, PaymentInProgress
from app.payments.domain.refund import NotAuthorised, RefundNotAllowed, RefundService
from app.payments.models import Payment, PaymentStateChange
from app.payments.refund_store import PaymentNotFound, RefundNotFound, SqlRefundStore

router = APIRouter(prefix="/api/v1/payments", tags=["Payments"])
refund_router = APIRouter(prefix="/api/v1/refund-requests", tags=["Refunds"])


class PayBillBody(BaseModel):
    wallet_id: UUID | None = None
    customer_id: UUID
    biller_code: str = Field(min_length=1, max_length=60)
    bill_reference: str = Field(min_length=1, max_length=100)
    amount: Decimal = Field(gt=Decimal("0"), max_digits=18, decimal_places=2)

    @field_validator("biller_code")
    @classmethod
    def _uppercase_code(cls, value: str) -> str:
        return value.strip().upper()


class PaymentOut(BaseModel):
    payment_id: UUID
    status: str
    replayed: bool = False
    bill_reference: str
    amount: Decimal
    service_fee: Decimal
    total_amount: Decimal


class HistoryItem(BaseModel):
    from_status: str | None
    to_status: str
    reason: str
    occurred_at: datetime


class RefundRequestBody(BaseModel):
    reason: str = Field(min_length=1, max_length=255)


class DecisionBody(BaseModel):
    approve: bool
    reason_code: str = Field(min_length=1, max_length=60)


class RefundOut(BaseModel):
    refund_id: UUID
    payment_id: UUID
    status: str
    reason: str


def _payment_out(row: Payment, replayed: bool = False) -> PaymentOut:
    return PaymentOut(
        payment_id=row.payment_id,
        status=row.status,
        replayed=replayed,
        bill_reference=row.bill_reference,
        amount=row.amount,
        service_fee=row.service_fee,
        total_amount=row.total_amount,
    )


def _load(session_factory: sessionmaker, payment_id: UUID) -> Payment:
    with session_factory() as session:
        row = session.get(Payment, payment_id)
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="payment not found")
    return row


def _refund_out(refund) -> RefundOut:
    return RefundOut(
        refund_id=refund.refund_id,
        payment_id=refund.payment_id,
        status=refund.status.value,
        reason=refund.reason,
    )


def _resolve_agent_wallet(session_factory: sessionmaker, agent_id: UUID) -> UUID:
    with session_factory() as session:
        row = session.execute(
            select(User.role, Wallet.wallet_id)
            .outerjoin(Wallet, Wallet.user_id == User.user_id)
            .where(User.user_id == agent_id)
        ).first()
    if row is None or row.role != "AGENT":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Authenticated actor is not an agent",
        )
    if row.wallet_id is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Agent wallet not found",
        )
    return row.wallet_id


@router.post("", response_model=PaymentOut)
def pay_bill(
    body: PayBillBody,
    response: Response,
    idempotency_key: str = Header(..., alias="Idempotency-Key", min_length=1, max_length=100),
    agent_id: UUID | None = Depends(optional_agent),
    session_factory: sessionmaker = Depends(get_session_factory),
    engine: Engine = Depends(get_engine),
    wallet=Depends(get_wallet_port),
    biller=Depends(get_biller_port),
    notifier=Depends(get_payment_notifier),
) -> PaymentOut:
    try:
        check_single_payment(body.amount)
    except SinglePaymentLimitExceeded as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc

    if agent_id is not None:
        paying_wallet_id = _resolve_agent_wallet(session_factory, agent_id)
    elif body.wallet_id is not None:
        paying_wallet_id = body.wallet_id
    else:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="wallet_id is required for customer payments",
        )

    fees = SqlFeeConfigStore(session_factory).build_calculator()
    service = PayBillService(
        payments=build_payment_service(biller, session_factory=session_factory, engine=engine),
        fees=fees,
        notifier=notifier,
        commission_payout=CommissionPayoutService(fees, wallet),
    )
    command = PayBillCommand(
        customer_id=body.customer_id,
        wallet_id=paying_wallet_id,
        biller=body.biller_code,
        bill_reference=body.bill_reference,
        amount=body.amount,
        idempotency_key=idempotency_key,
        paid_at=datetime.now(CAIRO_TZ),
        agent_id=agent_id,
    )
    try:
        result = service.pay(command)
    except (IdempotencyConflict, PaymentInProgress) as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc

    response.status_code = status.HTTP_200_OK if result.replayed else status.HTTP_201_CREATED
    return _payment_out(_load(session_factory, result.payment_id), replayed=result.replayed)


@router.get("/by-reference/{reference}", response_model=PaymentOut)
def get_by_reference(
    reference: str,
    _actor: UUID = Depends(require_support),
    session_factory: sessionmaker = Depends(get_session_factory),
) -> PaymentOut:
    prefix = "PAY-"
    if not reference.startswith(prefix):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="payment not found")
    try:
        payment_id = UUID(reference[len(prefix):])
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="payment not found") from exc
    return _payment_out(_load(session_factory, payment_id))


@router.get("/{payment_id}", response_model=PaymentOut)
def get_payment(
    payment_id: UUID,
    _actor: UUID = Depends(require_support),
    session_factory: sessionmaker = Depends(get_session_factory),
) -> PaymentOut:
    return _payment_out(_load(session_factory, payment_id))


@router.get("/{payment_id}/history", response_model=list[HistoryItem])
def payment_history(
    payment_id: UUID,
    _actor: UUID = Depends(require_support),
    session_factory: sessionmaker = Depends(get_session_factory),
) -> list[HistoryItem]:
    _load(session_factory, payment_id)
    with session_factory() as session:
        rows = (
            session.execute(
                select(PaymentStateChange)
                .where(PaymentStateChange.payment_id == payment_id)
                .order_by(PaymentStateChange.occurred_at)
            )
            .scalars()
            .all()
        )
    return [
        HistoryItem(
            from_status=row.from_status,
            to_status=row.to_status,
            reason=row.reason,
            occurred_at=row.occurred_at,
        )
        for row in rows
    ]


@router.post("/{payment_id}/refund-requests", response_model=RefundOut, status_code=201)
def request_refund(
    payment_id: UUID,
    body: RefundRequestBody,
    session_factory: sessionmaker = Depends(get_session_factory),
    wallet=Depends(get_wallet_port),
) -> RefundOut:
    service = RefundService(
        SqlRefundStore(session_factory), wallet, clock=lambda: datetime.now(CAIRO_TZ)
    )
    try:
        refund = service.request(payment_id, body.reason)
    except PaymentNotFound as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="payment not found") from exc
    except RefundNotAllowed as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    return _refund_out(refund)


@refund_router.post("/{refund_id}/decision", response_model=RefundOut)
def decide_refund(
    refund_id: UUID,
    body: DecisionBody,
    actor_id: UUID = Depends(require_support),
    session_factory: sessionmaker = Depends(get_session_factory),
    wallet=Depends(get_wallet_port),
) -> RefundOut:
    service = RefundService(
        SqlRefundStore(session_factory), wallet, clock=lambda: datetime.now(CAIRO_TZ)
    )
    try:
        refund = service.decide(refund_id, actor_id, "SUPPORT", body.approve, body.reason_code)
    except RefundNotFound as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="refund not found") from exc
    except NotAuthorised as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    except RefundNotAllowed as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    return _refund_out(refund)