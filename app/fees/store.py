from datetime import date
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import func, select, update

from app.accounts_wallet.models import AuditLog
from app.fees.domain.factory import build_strategy
from app.fees.domain.fee_calculator import FeeCalculator
from app.fees.models import FeePromotion, FeeRule


def _to_strategy_dict(
    fee_type: str,
    fee_value: Decimal,
    minimum_fee: Decimal | None,
    tier_threshold: Decimal | None,
    fee_above_threshold: Decimal | None,
) -> dict[str, Any]:
    if fee_type == "fixed":
        return {"type": "fixed", "fee": str(fee_value)}
    if fee_type == "percentage":
        if minimum_fee is None:
            raise ValueError("percentage fee rule requires minimum_fee")
        return {
            "type": "percentage",
            "rate": str(fee_value),
            "minimum": str(minimum_fee),
        }
    if fee_type == "tiered":
        if tier_threshold is None or fee_above_threshold is None:
            raise ValueError(
                "tiered fee rule requires tier_threshold and fee_above_threshold"
            )
        return {
            "type": "tiered",
            "threshold": str(tier_threshold),
            "fee_up_to_threshold": str(fee_value),
            "fee_above_threshold": str(fee_above_threshold),
        }
    raise ValueError(f"Unknown fee type: {fee_type}")


class SqlFeeConfigStore:
    """Persists fee rules and promotions so admins can edit them at runtime (FR-24)."""

    def __init__(self, session_factory) -> None:
        self._session_factory = session_factory

    def load_config(self) -> dict[str, Any]:
        with self._session_factory() as session:
            rules = (
                session.execute(select(FeeRule).where(FeeRule.is_active.is_(True)))
                .scalars()
                .all()
            )
            promo = session.execute(
                select(FeePromotion)
                .where(FeePromotion.is_active.is_(True))
                .order_by(FeePromotion.created_at.desc())
                .limit(1)
            ).scalar_one_or_none()

        config: dict[str, Any] = {
            "billers": {},
            "promotion": {"biller": None, "start": None, "end": None},
            "agent_commission_rate": "0.40",
        }
        for rule in rules:
            config["billers"][rule.biller_code.upper()] = rule.rule_name
            config[rule.rule_name] = _to_strategy_dict(
                rule.fee_type,
                rule.fee_value,
                rule.minimum_fee,
                rule.tier_threshold,
                rule.fee_above_threshold,
            )
            config["agent_commission_rate"] = str(rule.commission_rate)

        if promo is not None:
            config["promotion"] = {
                "biller": promo.biller_code.upper(),
                "start": promo.start_date.isoformat(),
                "end": promo.end_date.isoformat(),
            }
        return config

    def build_calculator(self) -> FeeCalculator:
        return FeeCalculator(self.load_config())

    def list_rules(self) -> list[FeeRule]:
        with self._session_factory() as session:
            return list(
                session.execute(
                    select(FeeRule).order_by(func.upper(FeeRule.biller_code))
                )
                .scalars()
                .all()
            )

    def get_active_promotion(self) -> FeePromotion | None:
        with self._session_factory() as session:
            return session.execute(
                select(FeePromotion)
                .where(FeePromotion.is_active.is_(True))
                .order_by(FeePromotion.created_at.desc())
                .limit(1)
            ).scalar_one_or_none()

    def upsert_rule(
        self,
        biller_code: str,
        rule_name: str,
        fee_type: str,
        fee_value: Decimal,
        minimum_fee: Decimal | None = None,
        tier_threshold: Decimal | None = None,
        fee_above_threshold: Decimal | None = None,
        commission_rate: Decimal = Decimal("0.4000"),
        actor_id: UUID | None = None,
        reason: str | None = None,
    ) -> None:
        if fee_value < 0 or (minimum_fee is not None and minimum_fee < 0):
            raise ValueError("fee values must be non-negative")
        if commission_rate < 0 or commission_rate > 1:
            raise ValueError("commission_rate must be between 0 and 1")
        strategy_dict = _to_strategy_dict(
            fee_type, fee_value, minimum_fee, tier_threshold, fee_above_threshold
        )
        build_strategy(strategy_dict)

        after_state = {
            "biller_code": biller_code,
            "rule_name": rule_name,
            "fee_type": fee_type,
            "fee_value": str(fee_value),
            "minimum_fee": str(minimum_fee) if minimum_fee is not None else None,
            "tier_threshold": str(tier_threshold) if tier_threshold is not None else None,
            "fee_above_threshold": (
                str(fee_above_threshold) if fee_above_threshold is not None else None
            ),
            "commission_rate": str(commission_rate),
        }

        with self._session_factory() as session:
            existing = session.execute(
                select(FeeRule).where(FeeRule.biller_code == biller_code.upper())
            ).scalar_one_or_none()
            before_state = None
            if existing is None:
                rule_id = uuid4()
                session.add(
                    FeeRule(
                        fee_rule_id=rule_id,
                        biller_code=biller_code.upper(),
                        rule_name=rule_name,
                        fee_type=fee_type,
                        fee_value=fee_value,
                        minimum_fee=minimum_fee,
                        tier_threshold=tier_threshold,
                        fee_above_threshold=fee_above_threshold,
                        commission_rate=commission_rate,
                        is_active=True,
                    )
                )
            else:
                rule_id = existing.fee_rule_id
                before_state = {
                    "biller_code": existing.biller_code,
                    "rule_name": existing.rule_name,
                    "fee_type": existing.fee_type,
                    "fee_value": str(existing.fee_value),
                    "minimum_fee": (
                        str(existing.minimum_fee)
                        if existing.minimum_fee is not None
                        else None
                    ),
                    "tier_threshold": (
                        str(existing.tier_threshold)
                        if existing.tier_threshold is not None
                        else None
                    ),
                    "fee_above_threshold": (
                        str(existing.fee_above_threshold)
                        if existing.fee_above_threshold is not None
                        else None
                    ),
                    "commission_rate": str(existing.commission_rate),
                }
                existing.rule_name = rule_name
                existing.fee_type = fee_type
                existing.fee_value = fee_value
                existing.minimum_fee = minimum_fee
                existing.tier_threshold = tier_threshold
                existing.fee_above_threshold = fee_above_threshold
                existing.commission_rate = commission_rate
                existing.is_active = True

            if reason is not None:
                session.add(
                    AuditLog(
                        actor_id=actor_id,
                        actor_type="ADMIN",
                        action="FEE_RULE_UPSERT",
                        entity_type="FEE_RULE",
                        entity_id=rule_id,
                        reason=reason,
                        before_state=before_state,
                        after_state=after_state,
                    )
                )
            session.commit()

    def set_promotion(
        self,
        biller_code: str,
        start_date: date,
        end_date: date,
        actor_id: UUID | None = None,
        reason: str | None = None,
    ) -> UUID:
        if end_date < start_date:
            raise ValueError("end_date must not precede start_date")
        promo_id = uuid4()
        with self._session_factory() as session:
            session.execute(
                update(FeePromotion)
                .where(FeePromotion.is_active.is_(True))
                .values(is_active=False)
            )
            session.add(
                FeePromotion(
                    promotion_id=promo_id,
                    biller_code=biller_code.upper(),
                    start_date=start_date,
                    end_date=end_date,
                    is_active=True,
                )
            )
            if reason is not None:
                session.add(
                    AuditLog(
                        actor_id=actor_id,
                        actor_type="ADMIN",
                        action="FEE_PROMOTION_SET",
                        entity_type="FEE_PROMOTION",
                        entity_id=promo_id,
                        reason=reason,
                        before_state=None,
                        after_state={
                            "biller_code": biller_code.upper(),
                            "start_date": start_date.isoformat(),
                            "end_date": end_date.isoformat(),
                        },
                    )
                )
            session.commit()
        return promo_id

    def clear_promotion(
        self,
        actor_id: UUID | None = None,
        reason: str | None = None,
    ) -> None:
        with self._session_factory() as session:
            active = (
                session.execute(
                    select(FeePromotion).where(FeePromotion.is_active.is_(True))
                )
                .scalars()
                .all()
            )
            session.execute(
                update(FeePromotion)
                .where(FeePromotion.is_active.is_(True))
                .values(is_active=False)
            )
            if reason is not None:
                for promo in active:
                    session.add(
                        AuditLog(
                            actor_id=actor_id,
                            actor_type="ADMIN",
                            action="FEE_PROMOTION_CLEAR",
                            entity_type="FEE_PROMOTION",
                            entity_id=promo.promotion_id,
                            reason=reason,
                            before_state={
                                "biller_code": promo.biller_code,
                                "is_active": True,
                            },
                            after_state={
                                "biller_code": promo.biller_code,
                                "is_active": False,
                            },
                        )
                    )
            session.commit()
