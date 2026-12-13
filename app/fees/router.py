"""FastAPI endpoints for fee quoting, fee rules, and promotions (US-17, US-24)."""

from datetime import date, datetime
from decimal import Decimal
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import sessionmaker

from app.common.domain.clock import CAIRO_TZ, NaiveDatetimeError
from app.common.deps import get_session_factory, require_admin
from app.fees.store import SqlFeeConfigStore

router = APIRouter(prefix="/api/v1/fees", tags=["Fees & Commissions"])


class FeeQuoteRequest(BaseModel):
    biller_code: str = Field(..., min_length=1)
    amount: Decimal = Field(..., gt=Decimal("0"))
    paid_at: datetime | None = None
    is_agent: bool = False


class FeeQuoteResponse(BaseModel):
    biller_code: str
    amount: str
    fee: str
    total: str
    agent_commission: str


class FeeRuleUpsertRequest(BaseModel):
    rule_name: str = Field(..., min_length=1, max_length=60)
    fee_type: Literal["fixed", "percentage", "tiered"]
    fee_value: Decimal = Field(..., ge=Decimal("0"))
    minimum_fee: Decimal | None = Field(default=None, ge=Decimal("0"))
    tier_threshold: Decimal | None = Field(default=None, ge=Decimal("0"))
    fee_above_threshold: Decimal | None = Field(default=None, ge=Decimal("0"))
    commission_rate: Decimal = Field(
        default=Decimal("0.4000"), ge=Decimal("0"), le=Decimal("1")
    )
    reason: str = Field(..., min_length=1)


class PromotionSetRequest(BaseModel):
    biller_code: str = Field(..., min_length=1, max_length=60)
    start_date: date
    end_date: date
    reason: str = Field(..., min_length=1)


@router.post("/quote", response_model=FeeQuoteResponse)
def quote_fee(
    body: FeeQuoteRequest,
    session_factory: sessionmaker = Depends(get_session_factory),
) -> FeeQuoteResponse:
    paid_at = body.paid_at or datetime.now(CAIRO_TZ)
    if paid_at.tzinfo is None or paid_at.utcoffset() is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="paid_at must be timezone-aware",
        )

    calculator = SqlFeeConfigStore(session_factory).build_calculator()
    try:
        fee = calculator.calculate_fee(body.biller_code, body.amount, paid_at)
    except (ValueError, NaiveDatetimeError) as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)
        ) from exc

    commission = (
        calculator.calculate_commission(fee) if body.is_agent else Decimal("0.00")
    )
    total = body.amount + fee
    return FeeQuoteResponse(
        biller_code=body.biller_code,
        amount=f"{body.amount:.2f}",
        fee=f"{fee:.2f}",
        total=f"{total:.2f}",
        agent_commission=f"{commission:.2f}",
    )


@router.get("/rules")
def list_fee_rules(
    session_factory: sessionmaker = Depends(get_session_factory),
) -> dict:
    store = SqlFeeConfigStore(session_factory)
    rules = store.list_rules()
    promo = store.get_active_promotion()
    return {
        "rules": [
            {
                "fee_rule_id": str(r.fee_rule_id),
                "biller_code": r.biller_code,
                "rule_name": r.rule_name,
                "fee_type": r.fee_type,
                "fee_value": str(r.fee_value),
                "minimum_fee": str(r.minimum_fee) if r.minimum_fee is not None else None,
                "tier_threshold": (
                    str(r.tier_threshold) if r.tier_threshold is not None else None
                ),
                "fee_above_threshold": (
                    str(r.fee_above_threshold)
                    if r.fee_above_threshold is not None
                    else None
                ),
                "commission_rate": str(r.commission_rate),
                "is_active": r.is_active,
            }
            for r in rules
        ],
        "active_promotion": (
            {
                "promotion_id": str(promo.promotion_id),
                "biller_code": promo.biller_code,
                "start_date": promo.start_date.isoformat(),
                "end_date": promo.end_date.isoformat(),
            }
            if promo is not None
            else None
        ),
    }


@router.put("/rules/{biller_code}")
def upsert_fee_rule(
    biller_code: str,
    body: FeeRuleUpsertRequest,
    actor_id: UUID | None = Depends(require_admin),
    session_factory: sessionmaker = Depends(get_session_factory),
) -> dict:
    store = SqlFeeConfigStore(session_factory)
    try:
        store.upsert_rule(
            biller_code=biller_code,
            rule_name=body.rule_name,
            fee_type=body.fee_type,
            fee_value=body.fee_value,
            minimum_fee=body.minimum_fee,
            tier_threshold=body.tier_threshold,
            fee_above_threshold=body.fee_above_threshold,
            commission_rate=body.commission_rate,
            actor_id=actor_id,
            reason=body.reason,
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)
        ) from exc

    return {"biller_code": biller_code, "status": "updated"}


@router.put("/promotion")
def set_promotion(
    body: PromotionSetRequest,
    actor_id: UUID | None = Depends(require_admin),
    session_factory: sessionmaker = Depends(get_session_factory),
) -> dict:
    store = SqlFeeConfigStore(session_factory)
    try:
        promo_id = store.set_promotion(
            biller_code=body.biller_code,
            start_date=body.start_date,
            end_date=body.end_date,
            actor_id=actor_id,
            reason=body.reason,
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)
        ) from exc

    return {
        "promotion_id": str(promo_id),
        "biller_code": body.biller_code,
        "start_date": body.start_date.isoformat(),
        "end_date": body.end_date.isoformat(),
    }


@router.delete("/promotion")
def clear_promotion(
    reason: str = Query(..., min_length=1),
    actor_id: UUID | None = Depends(require_admin),
    session_factory: sessionmaker = Depends(get_session_factory),
) -> dict:
    SqlFeeConfigStore(session_factory).clear_promotion(
        actor_id=actor_id, reason=reason
    )
    return {"status": "cleared"}
