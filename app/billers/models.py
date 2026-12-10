import uuid
from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Numeric,
    String,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.common.db import Base


class Biller(Base):
    __tablename__ = "billers"

    biller_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    code: Mapped[str] = mapped_column(String(50), unique=True)
    name: Mapped[str] = mapped_column(String(120))
    protocol: Mapped[str] = mapped_column(String(30))
    adapter_key: Mapped[str] = mapped_column(String(60))
    is_active: Mapped[bool] = mapped_column(Boolean, server_default="true")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class BillerService(Base):
    __tablename__ = "biller_services"

    service_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    biller_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("billers.biller_id", ondelete="CASCADE")
    )
    code: Mapped[str] = mapped_column(String(60))
    name: Mapped[str] = mapped_column(String(120))
    min_amount: Mapped[Decimal] = mapped_column(Numeric(18, 2), server_default="0.00")
    max_amount: Mapped[Decimal] = mapped_column(Numeric(18, 2))
    is_active: Mapped[bool] = mapped_column(Boolean, server_default="true")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    __table_args__ = (
        UniqueConstraint("biller_id", "code", name="uq_biller_services_biller_code"),
        CheckConstraint(
            "min_amount >= 0 AND max_amount >= min_amount",
            name="ck_biller_services_limits",
        ),
    )


class BillerRequiredField(Base):
    __tablename__ = "biller_required_fields"

    field_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    service_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("biller_services.service_id", ondelete="CASCADE")
    )
    field_name: Mapped[str] = mapped_column(String(80))
    field_type: Mapped[str] = mapped_column(String(30), server_default="string")
    is_required: Mapped[bool] = mapped_column(Boolean, server_default="true")

    __table_args__ = (
        UniqueConstraint(
            "service_id", "field_name", name="uq_biller_fields_service_name"
        ),
    )


class BillerCallback(Base):
    __tablename__ = "biller_callbacks"

    callback_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    biller_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("billers.biller_id"))
    event_id: Mapped[str] = mapped_column(String(120))
    payment_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("payments.payment_id"), nullable=True
    )
    payload: Mapped[dict] = mapped_column(JSONB)
    processing_status: Mapped[str] = mapped_column(String(30))
    received_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    __table_args__ = (
        UniqueConstraint(
            "biller_id", "event_id", name="uq_biller_callbacks_biller_event"
        ),
        CheckConstraint(
            "processing_status IN ('PROCESSED','DUPLICATE_IGNORED','FAILED')",
            name="ck_biller_callbacks_status",
        ),
    )
