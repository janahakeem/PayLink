import uuid
from datetime import date, datetime

from sqlalchemy import (
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.common.db import Base

TS = DateTime(timezone=True)


class ReconciliationReportModel(Base):
    __tablename__ = "reconciliation_reports"

    report_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    biller_code: Mapped[str] = mapped_column(String(60))
    file_date: Mapped[date] = mapped_column(Date)
    file_hash: Mapped[str] = mapped_column(String(64))
    file_status: Mapped[str] = mapped_column(String(20))
    flag_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(TS, server_default=func.now())

    __table_args__ = (
        UniqueConstraint(
            "biller_code", "file_date", "file_hash", name="uq_recon_report_file"
        ),
        CheckConstraint(
            "file_status IN ('VALID','FLAGGED')", name="ck_recon_report_status"
        ),
    )


class ReconciliationDifferenceModel(Base):
    __tablename__ = "reconciliation_differences"

    difference_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    report_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("reconciliation_reports.report_id", ondelete="CASCADE"),
    )
    difference_type: Mapped[str] = mapped_column(String(40))
    payment_reference: Mapped[str] = mapped_column(String(100))
    description: Mapped[str] = mapped_column(Text)

    __table_args__ = (
        CheckConstraint(
            "difference_type IN "
            "('MISMATCH','UNMATCHED_BILLER_RECORD','MISSING_FROM_SETTLEMENT')",
            name="ck_recon_diff_type",
        ),
        Index("ix_recon_diff_report", "report_id"),
    )


class ReconciliationResolutionModel(Base):
    __tablename__ = "reconciliation_resolutions"

    resolution_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    report_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("reconciliation_reports.report_id", ondelete="CASCADE"),
    )
    payment_reference: Mapped[str] = mapped_column(String(100))
    target_status: Mapped[str] = mapped_column(String(30))
    reason_code: Mapped[str] = mapped_column(String(60))

    __table_args__ = (
        CheckConstraint(
            "target_status IN ('COMPLETED','FAILED')",
            name="ck_recon_res_target_status",
        ),
        Index("ix_recon_res_report", "report_id"),
    )
