import uuid
from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    CheckConstraint,
    ForeignKey,
    Numeric,
    String,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.types import DateTime

from app.common.db import Base

TS = DateTime(timezone=True)  # all payment times are TIMESTAMPTZ


class Payment(Base):
    __tablename__ = "payments"

    payment_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    wallet_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("wallets.wallet_id")
    )
    service_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("biller_services.service_id"), nullable=True
    )
    agent_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.user_id"), nullable=True
    )
    idempotency_key: Mapped[str] = mapped_column(String(100))
    bill_reference: Mapped[str] = mapped_column(String(100))
    amount: Mapped[Decimal] = mapped_column(Numeric(18, 2))
    service_fee: Mapped[Decimal] = mapped_column(Numeric(18, 2))
    total_amount: Mapped[Decimal] = mapped_column(Numeric(18, 2))
    status: Mapped[str] = mapped_column(String(30))
    retry_count: Mapped[int] = mapped_column(default=0)
    unknown_since: Mapped[datetime | None] = mapped_column(TS, nullable=True)
    created_at: Mapped[datetime] = mapped_column(TS, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(TS, server_default=func.now())

    __table_args__ = (
        UniqueConstraint("wallet_id", "idempotency_key", name="uq_payments_wallet_key"),
        CheckConstraint(
            "status IN ('INITIATED','REJECTED','FUNDS_HELD','SENT_TO_BILLER',"
            "'COMPLETED','FAILED','UNKNOWN','REFUNDED')",
            name="ck_payments_status",
        ),
        CheckConstraint(
            "amount > 0 AND service_fee >= 0 AND total_amount = amount + service_fee",
            name="ck_payments_totals",
        ),
        CheckConstraint("retry_count >= 0", name="ck_payments_retry"),
        CheckConstraint(
            "status <> 'UNKNOWN' OR unknown_since IS NOT NULL",
            name="ck_payments_unknown_since",
        ),
    )
class PaymentStateChange(Base):
    __tablename__ = "payment_state_history"

    change_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    payment_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("payments.payment_id"), index=True
    )
    from_status: Mapped[str | None] = mapped_column(String(30), nullable=True)
    to_status: Mapped[str] = mapped_column(String(30))
    reason: Mapped[str] = mapped_column(String(60))
    occurred_at: Mapped[datetime] = mapped_column(TS, server_default=func.now())

    __table_args__ = (
        CheckConstraint(
            "to_status IN ('INITIATED','REJECTED','FUNDS_HELD','SENT_TO_BILLER',"
            "'COMPLETED','FAILED','UNKNOWN','REFUNDED')",
            name="ck_history_to_status",
        ),
    )


class RefundRequestRow(Base):
    __tablename__ = "refund_requests"

    refund_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    payment_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("payments.payment_id"), unique=True
    )
    status: Mapped[str] = mapped_column(String(20))
    reason: Mapped[str] = mapped_column(String(255))
    requested_at: Mapped[datetime] = mapped_column(TS)
    decided_at: Mapped[datetime | None] = mapped_column(TS, nullable=True)
    decided_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.user_id"), nullable=True
    )
    decision_reason_code: Mapped[str | None] = mapped_column(String(60), nullable=True)

    __table_args__ = (
        CheckConstraint(
            "status IN ('PENDING','APPROVED','REJECTED')", name="ck_refund_status"
        ),
    )