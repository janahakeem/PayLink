import uuid  ## generate unique identifiers for the system accounts
from datetime import datetime  ## for timestamp fields in the database models
from decimal import Decimal  ## for money

from sqlalchemy import (
    CheckConstraint,
    ForeignKey,
    Index,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.types import DateTime

from app.common.db import Base

TS = DateTime(timezone=True)


def _uuid_pk():
    return mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)


## the _uuid_pk function is a helper function that generates a primary key column for the models using UUIDs. It uses the mapped_column function from SQLAlchemy to define the column type and default value.


class User(Base):
    __tablename__ = "users"

    user_id: Mapped[uuid.UUID] = _uuid_pk()
    full_name: Mapped[str] = mapped_column(String(100))
    phone_number: Mapped[str] = mapped_column(String(20), unique=True)
    national_id: Mapped[str] = mapped_column(String(20), unique=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    role: Mapped[str] = mapped_column(String(20))
    verification_level: Mapped[str] = mapped_column(String(20), default="BASIC")
    account_status: Mapped[str] = mapped_column(String(20), default="ACTIVE")
    created_at: Mapped[datetime] = mapped_column(TS, server_default=func.now())

    __table_args__ = (
        CheckConstraint(
            "role IN ('CUSTOMER','AGENT','ADMIN','SUPPORT','SYSTEM')",
            name="ck_users_role",
        ),
        CheckConstraint(
            "verification_level IN ('BASIC','VERIFIED')", name="ck_users_level"
        ),
        CheckConstraint(
            "account_status IN ('ACTIVE','BLOCKED')", name="ck_users_status"
        ),
    )


class Wallet(Base):
    __tablename__ = "wallets"

    wallet_id: Mapped[uuid.UUID] = _uuid_pk()
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.user_id"), unique=True)
    currency: Mapped[str] = mapped_column(String(3), default="EGP")
    status: Mapped[str] = mapped_column(String(20), default="ACTIVE")
    created_at: Mapped[datetime] = mapped_column(TS, server_default=func.now())

    __table_args__ = (
        CheckConstraint("status IN ('ACTIVE','FROZEN')", name="ck_wallets_status"),
    )


class LedgerEntry(Base):
    __tablename__ = "ledger_entries"

    entry_id: Mapped[uuid.UUID] = _uuid_pk()
    wallet_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("wallets.wallet_id"))
    # FK على payments بيتضاف لما عضو 2 يعمل الجدول
    payment_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    entry_type: Mapped[str] = mapped_column(String(30))
    balance_type: Mapped[str] = mapped_column(String(20))
    amount: Mapped[Decimal] = mapped_column(Numeric(18, 2))  # موقّع: موجب أو سالب
    reference: Mapped[str] = mapped_column(String(100))
    created_at: Mapped[datetime] = mapped_column(TS, server_default=func.now())

    __table_args__ = (
        CheckConstraint("amount <> 0", name="ck_ledger_amount_nonzero"),
        CheckConstraint(
            "balance_type IN ('AVAILABLE','HELD')", name="ck_ledger_balance_type"
        ),
        CheckConstraint(
            "entry_type IN ('TOPUP','HOLD','RELEASE','CAPTURE','FEE','COMMISSION','REFUND')",
            name="ck_ledger_entry_type",
        ),
        # بيحمي top-up والدفعات من التكرار (reference لازم يكون فريد لكل عملية)
        UniqueConstraint(
            "wallet_id",
            "entry_type",
            "balance_type",
            "reference",
            name="uq_ledger_idempotent",
        ),
        Index("ix_ledger_wallet", "wallet_id"),
        Index("ix_ledger_payment", "payment_id"),
    )


class AccountBlock(Base):
    __tablename__ = "account_blocks"

    block_id: Mapped[uuid.UUID] = _uuid_pk()
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.user_id"))
    reason: Mapped[str] = mapped_column(String(255))
    blocked_until: Mapped[datetime | None] = mapped_column(
        TS, nullable=True
    )  # NULL = دائم
    created_by: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(TS, server_default=func.now())
    lifted_at: Mapped[datetime | None] = mapped_column(TS, nullable=True)
    block_type: Mapped[str] = mapped_column(String(20), default="MANUAL")

    __table_args__ = (
        CheckConstraint(
            "block_type IN ('MANUAL','VELOCITY')", name="ck_account_blocks_type"
        ),
        Index("ix_blocks_user", "user_id"),
    )


class AuditLog(Base):
    __tablename__ = "audit_logs"

    audit_id: Mapped[uuid.UUID] = _uuid_pk()
    actor_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.user_id"), nullable=True
    )
    actor_type: Mapped[str] = mapped_column(String(64))
    action: Mapped[str] = mapped_column(String(100))
    entity_type: Mapped[str] = mapped_column(String(50))
    entity_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    reason: Mapped[str] = mapped_column(Text)
    before_state: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    after_state: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    created_at: Mapped[datetime] = mapped_column(TS, server_default=func.now())

    __table_args__ = (Index("ix_audit_entity", "entity_type", "entity_id"),)