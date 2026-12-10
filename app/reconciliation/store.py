from collections.abc import Callable, Sequence
from datetime import date, datetime, time, timedelta, timezone
from uuid import UUID, uuid4

from sqlalchemy import select

from app.accounts_wallet.models import AuditLog
from app.common.domain.clock import CAIRO_TZ
from app.payments.domain.lifecycle import PaymentStatus, transition
from app.payments.domain.ports import WalletPort
from app.payments.models import Payment
from app.reconciliation.domain.reconciler import PaymentSnapshot
from app.reconciliation.domain.report import (
    DifferenceType,
    ReconciliationDifference,
    ReconciliationReport,
    ResolutionInstruction,
)
from app.reconciliation.domain.settlement_file import SettlementFileStatus
from app.reconciliation.models import (
    ReconciliationDifferenceModel,
    ReconciliationReportModel,
    ReconciliationResolutionModel,
)


def _parse_payment_id(reference: str) -> UUID:
    raw = reference[4:] if reference.startswith("PAY-") else reference
    return UUID(raw)


class SqlReconciliationReportStore:
    """Persists reconciliation reports, differences, and applied resolutions."""

    def __init__(self, session_factory) -> None:
        self._session_factory = session_factory

    def get_by_file_hash(
        self, biller: str, file_date: date, file_hash: str
    ) -> ReconciliationReport | None:
        with self._session_factory() as session:
            row = session.execute(
                select(ReconciliationReportModel).where(
                    ReconciliationReportModel.biller_code == biller,
                    ReconciliationReportModel.file_date == file_date,
                    ReconciliationReportModel.file_hash == file_hash,
                )
            ).scalar_one_or_none()
            if row is None:
                return None

            diff_rows = (
                session.execute(
                    select(ReconciliationDifferenceModel).where(
                        ReconciliationDifferenceModel.report_id == row.report_id
                    )
                )
                .scalars()
                .all()
            )
            res_rows = (
                session.execute(
                    select(ReconciliationResolutionModel).where(
                        ReconciliationResolutionModel.report_id == row.report_id
                    )
                )
                .scalars()
                .all()
            )

        return ReconciliationReport(
            file_status=SettlementFileStatus(row.file_status),
            flag_reason=row.flag_reason,
            differences=tuple(
                ReconciliationDifference(
                    type=DifferenceType(d.difference_type),
                    reference=d.payment_reference,
                    description=d.description,
                )
                for d in diff_rows
            ),
            instructions=tuple(
                ResolutionInstruction(
                    reference=r.payment_reference,
                    target_status=r.target_status,
                    reason_code=r.reason_code,
                )
                for r in res_rows
            ),
        )

    def save(
        self,
        biller: str,
        file_date: date,
        file_hash: str,
        report: ReconciliationReport,
    ) -> None:
        report_id = uuid4()
        with self._session_factory() as session:
            session.add(
                ReconciliationReportModel(
                    report_id=report_id,
                    biller_code=biller,
                    file_date=file_date,
                    file_hash=file_hash,
                    file_status=report.file_status.value,
                    flag_reason=report.flag_reason,
                )
            )
            for diff in report.differences:
                session.add(
                    ReconciliationDifferenceModel(
                        report_id=report_id,
                        difference_type=diff.type.value,
                        payment_reference=diff.reference,
                        description=diff.description,
                    )
                )
            for inst in report.instructions:
                session.add(
                    ReconciliationResolutionModel(
                        report_id=report_id,
                        payment_reference=inst.reference,
                        target_status=inst.target_status,
                        reason_code=inst.reason_code,
                    )
                )
            session.commit()


class SqlPaymentReader:
    """Loads PayLink payments created on a given Africa/Cairo calendar day."""

    def __init__(
        self,
        session_factory,
        service_ids_by_biller: dict[str, Sequence[UUID]] | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._service_ids_by_biller = service_ids_by_biller or {}

    def list_for_reconciliation(
        self, biller: str, file_date: date
    ) -> list[PaymentSnapshot]:
        day_start = datetime.combine(file_date, time.min, tzinfo=CAIRO_TZ).astimezone(
            timezone.utc
        )
        day_end = (
            datetime.combine(file_date, time.min, tzinfo=CAIRO_TZ) + timedelta(days=1)
        ).astimezone(timezone.utc)

        query = select(Payment).where(
            Payment.created_at >= day_start,
            Payment.created_at < day_end,
        )
        service_ids = self._service_ids_by_biller.get(biller)
        if service_ids is not None:
            query = query.where(Payment.service_id.in_(service_ids))

        with self._session_factory() as session:
            rows = session.execute(query).scalars().all()

        return [
            PaymentSnapshot(
                reference=f"PAY-{row.payment_id}",
                amount=row.amount,
                status=row.status,
            )
            for row in rows
        ]


class SqlUnknownPaymentResolver:
    """Applies settlement resolution instructions to Unknown payments with audit log."""

    def __init__(
        self,
        session_factory,
        wallet: WalletPort,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._session_factory = session_factory
        self._wallet = wallet
        self._clock = clock or (lambda: datetime.now(CAIRO_TZ))

    def resolve(self, instruction: ResolutionInstruction) -> None:
        payment_id = _parse_payment_id(instruction.reference)
        with self._session_factory() as session:
            payment = session.get(Payment, payment_id)
            if payment is None or payment.status != PaymentStatus.UNKNOWN.value:
                return

            if instruction.target_status == PaymentStatus.COMPLETED.value:
                new_status = transition(PaymentStatus.UNKNOWN, "biller_confirmed")
                self._wallet.capture(
                    instruction.reference, payment.amount, payment.service_fee
                )
            elif instruction.target_status == PaymentStatus.FAILED.value:
                failed = transition(PaymentStatus.UNKNOWN, "biller_refused")
                self._wallet.release_hold(instruction.reference)
                new_status = transition(failed, "hold_released")
            else:
                raise ValueError(
                    f"Unsupported resolution target status: {instruction.target_status}"
                )

            payment.status = new_status.value
            payment.unknown_since = None
            payment.updated_at = self._clock()
            session.add(
                AuditLog(
                    actor_id=None,
                    actor_type="SYSTEM",
                    action="RECONCILIATION_RESOLVE",
                    entity_type="PAYMENT",
                    entity_id=payment.payment_id,
                    reason=instruction.reason_code,
                    before_state={"status": PaymentStatus.UNKNOWN.value},
                    after_state={"status": new_status.value},
                )
            )
            session.commit()
