"""REST endpoints for customer/agent accounts and wallet operations."""

from decimal import Decimal
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy.engine import Engine

from app.accounts_wallet.domain.accounts import AccountService
from app.accounts_wallet.domain.service import WalletService
from app.common.db import get_engine
from app.common.errors import WalletError, WalletNotFound

router = APIRouter(prefix="/api/v1/accounts", tags=["Accounts & Wallets"])


class RegisterRequest(BaseModel):
    full_name: str = Field(..., min_length=1, max_length=100)
    phone: str = Field(..., min_length=1, max_length=20)
    national_id: str = Field(..., min_length=1, max_length=20)
    password: str = Field(..., min_length=1)
    role: Literal["CUSTOMER", "AGENT"] = "CUSTOMER"


class ReasonRequest(BaseModel):
    reason: str = Field(..., min_length=1)


class TopUpRequest(BaseModel):
    amount: Decimal = Field(..., gt=Decimal("0"))
    source: Literal["CARD", "AGENT_CASH"]
    reference: str = Field(..., min_length=1, max_length=100)
    confirmed: bool = True


def _services(engine: Engine):
    return AccountService(engine), WalletService(engine)


def _admin_or_support(
    x_actor_role: str | None = Header(default=None),
    x_actor_id: str | None = Header(default=None),
) -> UUID:
    if (x_actor_role or "").upper() not in {"ADMIN", "SUPPORT"}:
        raise HTTPException(status_code=403, detail="ADMIN or SUPPORT role required")
    if not x_actor_id:
        raise HTTPException(status_code=400, detail="Valid X-Actor-Id header is required")
    try:
        return UUID(x_actor_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Valid X-Actor-Id header is required") from exc


def _optional_actor(
    x_actor_role: str | None = Header(default=None),
    x_actor_id: str | None = Header(default=None),
) -> UUID | None:
    if x_actor_id is None:
        return None
    try:
        actor_id = UUID(x_actor_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="X-Actor-Id must be a valid UUID") from exc
    if (x_actor_role or "").upper() not in {"CUSTOMER", "AGENT"}:
        raise HTTPException(status_code=403, detail="CUSTOMER or AGENT role required")
    return actor_id


def _wallet_error(exc: WalletError) -> HTTPException:
    code = status.HTTP_404_NOT_FOUND if isinstance(exc, WalletNotFound) else status.HTTP_400_BAD_REQUEST
    return HTTPException(status_code=code, detail=str(exc))


@router.post("/register", status_code=status.HTTP_201_CREATED)
def register(body: RegisterRequest, engine: Engine = Depends(get_engine)) -> dict:
    accounts, _ = _services(engine)
    try:
        user_id, wallet_id = accounts.register_customer(
            body.full_name, body.phone, body.national_id, body.password, role=body.role
        )
    except WalletError as exc:
        raise _wallet_error(exc) from exc
    return {"user_id": str(user_id), "wallet_id": str(wallet_id), "role": body.role,
            "verification_level": "BASIC"}


@router.post("/{user_id}/verify")
def verify(user_id: UUID, actor_id: UUID = Depends(_admin_or_support),
           engine: Engine = Depends(get_engine)) -> dict:
    accounts, _ = _services(engine)
    try:
        accounts.upgrade_to_verified(user_id, actor_id)
    except WalletError as exc:
        raise _wallet_error(exc) from exc
    return {"user_id": str(user_id), "verification_level": "VERIFIED"}


@router.post("/{user_id}/block")
def block(user_id: UUID, body: ReasonRequest,
          actor_id: UUID = Depends(_admin_or_support),
          engine: Engine = Depends(get_engine)) -> dict:
    accounts, _ = _services(engine)
    try:
        accounts.block_account(user_id, actor_id, body.reason)
    except WalletError as exc:
        raise _wallet_error(exc) from exc
    return {"user_id": str(user_id), "account_status": "BLOCKED"}


@router.post("/{user_id}/unblock")
def unblock(user_id: UUID, body: ReasonRequest,
            actor_id: UUID = Depends(_admin_or_support),
            engine: Engine = Depends(get_engine)) -> dict:
    accounts, _ = _services(engine)
    try:
        accounts.unblock_account(user_id, actor_id, body.reason)
    except WalletError as exc:
        raise _wallet_error(exc) from exc
    with engine.connect() as conn:
        from sqlalchemy import text
        account_status = conn.execute(
            text("SELECT account_status FROM users WHERE user_id = :u"), {"u": user_id}
        ).scalar_one()
    return {"user_id": str(user_id), "account_status": account_status}


@router.get("/wallets/{wallet_id}/balance", responses={404: {"description": "Wallet not found"}})
def balance(wallet_id: UUID, engine: Engine = Depends(get_engine)) -> dict:
    try:
        result = WalletService(engine).get_balance(wallet_id)
    except WalletError as exc:
        raise _wallet_error(exc) from exc
    return {key: str(value) for key, value in result.items()}


@router.get("/wallets/{wallet_id}/transactions", responses={404: {"description": "Wallet not found"}})
def transactions(wallet_id: UUID, engine: Engine = Depends(get_engine)) -> dict:
    try:
        rows = WalletService(engine).get_transactions(wallet_id)
    except WalletError as exc:
        raise _wallet_error(exc) from exc
    return {"transactions": [
        {"entry_type": row["entry_type"], "balance_type": row["balance_type"],
         "amount": str(row["amount"]), "reference": row["reference"],
         "created_at": row["created_at"].isoformat() if row["created_at"] else None}
        for row in rows
    ]}


@router.post("/wallets/{wallet_id}/top-up", status_code=status.HTTP_201_CREATED)
def top_up(wallet_id: UUID, body: TopUpRequest,
           actor_id: UUID | None = Depends(_optional_actor),
           engine: Engine = Depends(get_engine)) -> dict:
    try:
        WalletService(engine).top_up(
            wallet_id, body.amount, body.source, body.reference,
            confirmed=body.confirmed, actor_id=actor_id,
        )
    except WalletError as exc:
        raise _wallet_error(exc) from exc
    return {"wallet_id": str(wallet_id), "amount": f"{body.amount:.2f}",
            "source": body.source, "service_fee": "0.00", "status": "credited"}
