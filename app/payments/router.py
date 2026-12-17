"""Payment endpoints: inquiry, pay a bill, callbacks, recovery, support search/history, refunds.

Covers FR-8, FR-9, FR-13, FR-14, FR-18, FR-20 and FR-27. Customer identity comes from
the request body until the team agrees an authentication method (recorded as a gap in the ADR).
"""

import hmac
import os
from datetime import datetime
from decimal import Decimal
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Response, status
from pydantic import BaseModel, Field, StringConstraints, field_validator
from sqlalchemy import func, select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import sessionmaker

from app.accounts_wallet.models import LedgerEntry, User, Wallet
from app.billers.models import Biller, BillerCallback, BillerService
from app.biller_integration.domain.ports import BillerUnavailableError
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
from app.payments.callback_store import SqlCallbackStore
from app.payments.deps import get_biller_port, get_payment_notifier
from app.payments.domain.callbacks import (
    BillerCallbackService,
    CallbackInput,
    CallbackPaymentNotFound,
    InvalidCallbackPayload,
    UnauthenticatedCallback,
)
from app.payments.domain.limits import SinglePaymentLimitExceeded, check_single_payment
from app.payments.domain.pay_bill import PayBillCommand, PayBillService
from app.payments.domain.ports import IdempotencyConflict, PaymentInProgress
from app.payments.domain.recovery import RecoveryService
from app.payments.domain.refund import NotAuthorised, RefundNotAllowed, RefundService
from app.payments.models import Payment, PaymentStateChange, RefundRequestRow
from app.payments.refund_store import PaymentNotFound, RefundNotFound, SqlRefundStore
from app.payments.store import SqlIdempotencyStore

router = APIRouter(prefix="/api/v1/payments", tags=["Payments"])
refund_router = APIRouter(prefix="/api/v1/refund-requests", tags=["Refunds"])

_STATUS_MESSAGES = {
    "COMPLETED": "Payment completed.",
    "SENT_TO_BILLER": "Payment submitted to biller and awaiting confirmation.",
    "UNKNOWN": "Payment is being processed; we will confirm once the biller responds.",
    "REFUNDED": "Payment failed and held funds were returned to your wallet.",
    "REJECTED": "Payment was rejected.",
}


BillReference = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]


class PayBillBody(BaseModel):
    wallet_id: UUID | None = None
    customer_id: UUID
    biller_code: str = Field(min_length=1, max_length=60)
    service_code: str | None = Field(default=None, min_length=1, max_length=60)
    bill_reference: BillReference
    amount: Decimal = Field(gt=Decimal("0"), max_digits=18, decimal_places=2)

    @field_validator("biller_code")
    @classmethod
    def _uppercase_code(cls, value: str) -> str:
        return value.strip().upper()


class BillInquiryBody(BaseModel):
    biller_code: str = Field(min_length=1, max_length=60)
    service_code: str | None = Field(default=None, min_length=1, max_length=60)
    bill_reference: BillReference
    amount: Decimal | None = Field(
        default=None, gt=Decimal("0"), max_digits=18, decimal_places=2
    )

    @field_validator("biller_code")
    @classmethod
    def _uppercase_code(cls, value: str) -> str:
        return value.strip().upper()


class BillInquiryOut(BaseModel):
    biller_code: str
    bill_reference: str
    amount: Decimal
    service_fee: Decimal
    total_amount: Decimal
    is_verified: bool
    message: str = ""


class PaymentOut(BaseModel):
    payment_id: UUID
    status: str
    replayed: bool = False
    bill_reference: str
    amount: Decimal
    service_fee: Decimal
    total_amount: Decimal
    message: str | None = None


class HistoryItem(BaseModel):
    from_status: str | None
    to_status: str
    reason: str
    occurred_at: datetime


class LedgerEntryItem(BaseModel):
    entry_type: str
    balance_type: str
    amount: Decimal
    reference: str
    created_at: datetime


class CallbackItem(BaseModel):
    event_id: str
    processing_status: str
    received_at: datetime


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
    decided_at: datetime | None = None
    decision_reason_code: str | None = None


class FullPaymentHistoryOut(BaseModel):
    payment: PaymentOut
    retry_count: int
    unknown_since: datetime | None = None
    state_history: list[HistoryItem]
    ledger_entries: list[LedgerEntryItem]
    callbacks: list[CallbackItem]
    refund_request: RefundOut | None = None


class TopUpNetCallbackBody(BaseModel):
    clientReference: str = Field(min_length=1, max_length=120)
    eventId: str = Field(min_length=1, max_length=120)
    status: str = Field(min_length=1, max_length=30)
    reason: str = ""


def _payment_out(row: Payment, replayed: bool = False) -> PaymentOut:
    return PaymentOut(
        payment_id=row.payment_id,
        status=row.status,
        replayed=replayed,
        bill_reference=row.bill_reference,
        amount=row.amount,
        service_fee=row.service_fee,
        total_amount=row.total_amount,
        message=_STATUS_MESSAGES.get(row.status),
    )


def _load(session_factory: sessionmaker, payment_id: UUID) -> Payment:
    with session_factory() as session:
        row = session.get(Payment, payment_id)
    if row is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="payment not found"
        )
    return row


def _refund_out(refund) -> RefundOut:
    return RefundOut(
        refund_id=refund.refund_id,
        payment_id=refund.payment_id,
        status=refund.status.value if hasattr(refund.status, "value") else refund.status,
        reason=refund.reason,
        decided_at=refund.decided_at,
        decision_reason_code=refund.decision_reason_code,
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


def _resolve_customer_wallet(
    session_factory: sessionmaker, wallet_id: UUID, customer_id: UUID
) -> UUID:
    # Check the declared customer against the stored wallet owner.
    # This is not authentication: the identity itself still comes from the request.
    with session_factory() as session:
        owner = session.execute(
            select(Wallet.user_id).where(Wallet.wallet_id == wallet_id)
        ).scalar_one_or_none()
    if owner is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Wallet not found")
    if owner != customer_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Wallet does not belong to the declared customer",
        )
    return wallet_id


def _resolve_catalog_service(
    session_factory: sessionmaker,
    biller_code: str,
    amount: Decimal | None,
    service_code: str | None = None,
) -> UUID | None:
    """Validate biller and service availability against the Biller Catalog."""
    with session_factory() as session:
        biller = session.execute(
            select(Biller).where(func.upper(Biller.code) == biller_code.upper())
        ).scalar_one_or_none()
        if biller is None:
            has_catalog = (
                session.execute(select(Biller.biller_id).limit(1)).first() is not None
            )
            if has_catalog:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail=f"Biller {biller_code} was not found",
                )
            return None

        if not biller.is_active:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"Biller {biller_code} is currently unavailable",
            )

        services = (
            session.execute(
                select(BillerService)
                .where(BillerService.biller_id == biller.biller_id)
                .order_by(BillerService.created_at, BillerService.code)
            )
            .scalars()
            .all()
        )
        if service_code is not None:
            target = next(
                (s for s in services if s.code.upper() == service_code.strip().upper()),
                None,
            )
        else:
            target = next((s for s in services if s.is_active), services[0] if services else None)

        if target is None or not target.is_active:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"Service for {biller_code} is currently unavailable",
            )
        if amount is not None and (
            amount < target.min_amount or amount > target.max_amount
        ):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=(
                    f"Amount {amount} must be between {target.min_amount} and "
                    f"{target.max_amount} EGP for {biller_code}"
                ),
            )
        return target.service_id


def _verify_callback_secret(
    biller_code: str,
    x_callback_secret: str | None,
    authorization: str | None,
) -> bool:
    expected = os.getenv(f"{biller_code.upper()}_CALLBACK_SECRET") or os.getenv(
        "BILLER_CALLBACK_SECRET"
    )
    if not expected:
        return True
    provided = x_callback_secret
    if not provided and authorization and authorization.lower().startswith("bearer "):
        provided = authorization[7:].strip()
    if not provided:
        return False
    return hmac.compare_digest(provided, expected)


@router.post("/inquiry", response_model=BillInquiryOut)
def inquire_bill(
    body: BillInquiryBody,
    session_factory: sessionmaker = Depends(get_session_factory),
    biller=Depends(get_biller_port),
) -> BillInquiryOut:
    _resolve_catalog_service(
        session_factory, body.biller_code, body.amount, body.service_code
    )

    if hasattr(biller, "inquire"):
        try:
            inquiry = biller.inquire(body.biller_code, body.bill_reference)
        except BillerUnavailableError as exc:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)
            ) from exc
    else:
        inquiry = None

    if inquiry is not None and inquiry.is_verified and inquiry.amount_due is not None:
        bill_amount = inquiry.amount_due
        is_verified = True
        message = inquiry.message
    else:
        if body.amount is None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="amount is required for billers without live bill inquiry",
            )
        bill_amount = body.amount
        is_verified = False
        message = (
            inquiry.message
            if inquiry is not None and inquiry.message
            else "Biller does not support live inquiry; amount has not been verified."
        )

    calculator = SqlFeeConfigStore(session_factory).build_calculator()
    try:
        fee = calculator.calculate_fee(
            body.biller_code, bill_amount, datetime.now(CAIRO_TZ)
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
        ) from exc

    return BillInquiryOut(
        biller_code=body.biller_code,
        bill_reference=body.bill_reference,
        amount=bill_amount,
        service_fee=fee,
        total_amount=bill_amount + fee,
        is_verified=is_verified,
        message=message,
    )


@router.post(
    "",
    response_model=PaymentOut,
    responses={
        403: {"description": "Wallet does not belong to the declared customer or invalid agent"},
        404: {"description": "Wallet or biller not found"},
    },
)
def pay_bill(
    body: PayBillBody,
    response: Response,
    idempotency_key: str = Header(
        ..., alias="Idempotency-Key", min_length=1, max_length=100
    ),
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
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
        ) from exc

    service_id = _resolve_catalog_service(
        session_factory, body.biller_code, body.amount, body.service_code
    )

    if agent_id is not None:
        paying_wallet_id = _resolve_agent_wallet(session_factory, agent_id)
    elif body.wallet_id is not None:
        paying_wallet_id = _resolve_customer_wallet(
            session_factory, body.wallet_id, body.customer_id
        )
    else:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="wallet_id is required for customer payments",
        )

    fees = SqlFeeConfigStore(session_factory).build_calculator()
    service = PayBillService(
        payments=build_payment_service(
            biller, session_factory=session_factory, engine=engine
        ),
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
        service_id=service_id,
    )
    try:
        result = service.pay(command)
    except (IdempotencyConflict, PaymentInProgress) as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail=str(exc)
        ) from exc
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
        ) from exc

    response.status_code = (
        status.HTTP_200_OK if result.replayed else status.HTTP_201_CREATED
    )
    return _payment_out(_load(session_factory, result.payment_id), replayed=result.replayed)


@router.post("/callbacks/{biller_code}")
def receive_biller_callback(
    biller_code: str,
    body: TopUpNetCallbackBody,
    x_callback_secret: str | None = Header(default=None),
    authorization: str | None = Header(default=None),
    session_factory: sessionmaker = Depends(get_session_factory),
    wallet=Depends(get_wallet_port),
    notifier=Depends(get_payment_notifier),
) -> dict:
    is_authenticated = _verify_callback_secret(
        biller_code, x_callback_secret, authorization
    )
    fees = SqlFeeConfigStore(session_factory).build_calculator()
    service = BillerCallbackService(
        store=SqlCallbackStore(session_factory),
        wallet=wallet,
        notifier=notifier,
        commission_payout=CommissionPayoutService(fees, wallet),
        clock=lambda: datetime.now(CAIRO_TZ),
    )
    try:
        result = service.process(
            CallbackInput(
                biller_code=biller_code.strip().upper(),
                event_id=body.eventId,
                client_reference=body.clientReference,
                status=body.status,
                payload=body.model_dump(),
                reason=body.reason,
                is_authenticated=is_authenticated,
            )
        )
    except UnauthenticatedCallback as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail=str(exc)
        ) from exc
    except InvalidCallbackPayload as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
        ) from exc
    except CallbackPaymentNotFound as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)
        ) from exc

    return {
        "status": result.outcome.value,
        "payment_id": str(result.payment_id),
        "payment_status": result.payment_status.value,
    }


@router.post("/recovery/run")
def run_payment_recovery(
    session_factory: sessionmaker = Depends(get_session_factory),
    wallet=Depends(get_wallet_port),
    biller=Depends(get_biller_port),
    notifier=Depends(get_payment_notifier),
) -> dict:
    now = datetime.now(CAIRO_TZ)
    fees = SqlFeeConfigStore(session_factory).build_calculator()
    recovery = RecoveryService(
        store=SqlIdempotencyStore(session_factory),
        wallet=wallet,
        biller=biller,
        commission_payout=CommissionPayoutService(fees, wallet),
        notifier=notifier,
    )
    expired = recovery.expire_stale_sent_to_biller(now)
    checked = recovery.run_due(now)
    return {"expired_to_unknown": expired, "checked": checked}


@router.get("/by-reference/{reference}", response_model=PaymentOut)
def get_by_reference(
    reference: str,
    _actor: UUID = Depends(require_support),
    session_factory: sessionmaker = Depends(get_session_factory),
) -> PaymentOut:
    prefix = "PAY-"
    if not reference.startswith(prefix):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="payment not found"
        )
    try:
        payment_id = UUID(reference[len(prefix) :])
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="payment not found"
        ) from exc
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


@router.get("/{payment_id}/full-history", response_model=FullPaymentHistoryOut)
def full_payment_history(
    payment_id: UUID,
    _actor: UUID = Depends(require_support),
    session_factory: sessionmaker = Depends(get_session_factory),
) -> FullPaymentHistoryOut:
    row = _load(session_factory, payment_id)
    refs = (f"PAY-{payment_id}", f"REFUND-{payment_id}", f"COMM-{payment_id}")
    with session_factory() as session:
        changes = (
            session.execute(
                select(PaymentStateChange)
                .where(PaymentStateChange.payment_id == payment_id)
                .order_by(PaymentStateChange.occurred_at)
            )
            .scalars()
            .all()
        )
        ledger = (
            session.execute(
                select(LedgerEntry)
                .where(LedgerEntry.reference.in_(refs))
                .order_by(LedgerEntry.created_at)
            )
            .scalars()
            .all()
        )
        callbacks = (
            session.execute(
                select(BillerCallback)
                .where(BillerCallback.payment_id == payment_id)
                .order_by(BillerCallback.received_at)
            )
            .scalars()
            .all()
        )
        refund_row = session.execute(
            select(RefundRequestRow).where(RefundRequestRow.payment_id == payment_id)
        ).scalar_one_or_none()
    return FullPaymentHistoryOut(
        payment=_payment_out(row),
        retry_count=row.retry_count,
        unknown_since=row.unknown_since,
        state_history=[
            HistoryItem(
                from_status=c.from_status,
                to_status=c.to_status,
                reason=c.reason,
                occurred_at=c.occurred_at,
            )
            for c in changes
        ],
        ledger_entries=[
            LedgerEntryItem(
                entry_type=e.entry_type,
                balance_type=e.balance_type,
                amount=e.amount,
                reference=e.reference,
                created_at=e.created_at,
            )
            for e in ledger
        ],
        callbacks=[
            CallbackItem(
                event_id=cb.event_id,
                processing_status=cb.processing_status,
                received_at=cb.received_at,
            )
            for cb in callbacks
        ],
        refund_request=_refund_out(refund_row) if refund_row is not None else None,
    )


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
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="payment not found"
        ) from exc
    except RefundNotAllowed as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail=str(exc)
        ) from exc
    return _refund_out(refund)


@refund_router.get("/{refund_id}", response_model=RefundOut)
def get_refund_request(
    refund_id: UUID,
    _actor_id: UUID = Depends(require_support),
    session_factory: sessionmaker = Depends(get_session_factory),
) -> RefundOut:
    try:
        refund = SqlRefundStore(session_factory).get(refund_id)
    except RefundNotFound as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="refund not found"
        ) from exc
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
        refund = service.decide(
            refund_id, actor_id, "SUPPORT", body.approve, body.reason_code
        )
    except RefundNotFound as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="refund not found"
        ) from exc
    except NotAuthorised as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)
        ) from exc
    except RefundNotAllowed as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail=str(exc)
        ) from exc
    return _refund_out(refund)
