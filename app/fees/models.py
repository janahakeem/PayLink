import uuid
from datetime import date, datetime
from decimal import Decimal

import sqlalchemy as sa
from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    Numeric,
    String,
    Uuid,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.common.db import Base

TS = DateTime(timezone=True)


class FeeRule(Base):
    __tablename__ = "fee_rules"

    fee_rule_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    biller_code: Mapped[str] = mapped_column(String(60), unique=True)
    rule_name: Mapped[str] = mapped_column(String(60))
    fee_type: Mapped[str] = mapped_column(String(20))
    fee_value: Mapped[Decimal] = mapped_column(Numeric(18, 4))
    minimum_fee: Mapped[Decimal | None] = mapped_column(Numeric(18, 2), nullable=True)
    tier_threshold: Mapped[Decimal | None] = mapped_column(
        Numeric(18, 2), nullable=True
    )
    fee_above_threshold: Mapped[Decimal | None] = mapped_column(
        Numeric(18, 2), nullable=True
    )
    commission_rate: Mapped[Decimal] = mapped_column(
        Numeric(6, 4), default=Decimal("0.4000")
    )
    is_active: Mapped[bool] = mapped_column(
        Boolean, default=True, server_default=sa.true()
    )
    updated_at: Mapped[datetime] = mapped_column(
        TS, server_default=func.now(), onupdate=func.now()
    )

    __table_args__ = (
        CheckConstraint(
            "fee_type IN ('fixed','percentage','tiered')",
            name="ck_fee_rules_type",
        ),
        CheckConstraint("fee_value >= 0", name="ck_fee_rules_value_nonneg"),
        CheckConstraint(
            "commission_rate >= 0 AND commission_rate <= 1",
            name="ck_fee_rules_commission_rate",
        ),
    )


class FeePromotion(Base):
    __tablename__ = "fee_promotions"

    promotion_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    biller_code: Mapped[str] = mapped_column(String(60))
    start_date: Mapped[date] = mapped_column(Date)
    end_date: Mapped[date] = mapped_column(Date)
    is_active: Mapped[bool] = mapped_column(
        Boolean, default=True, server_default=sa.true()
    )
    created_at: Mapped[datetime] = mapped_column(TS, server_default=func.now())

    __table_args__ = (
        CheckConstraint("end_date >= start_date", name="ck_fee_promotions_dates"),
    )
