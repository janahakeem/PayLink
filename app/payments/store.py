from uuid import UUID

from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert

from app.payments.domain.lifecycle import PaymentStatus
from app.payments.models import Payment
from app.payments.domain.ports import PaymentRecord, PaymentRequest


class SqlIdempotencyStore:
    """Real store. The UNIQUE constraint decides which of several simultaneous inserts wins."""

    def __init__(self, session_factory) -> None:
        self._session_factory = session_factory

    def get_or_reserve(self, request: PaymentRequest, payment_id: UUID) -> tuple[bool, PaymentRecord]:
        with self._session_factory() as session:
            inserted = session.execute(
                insert(Payment)
                .values(
                    payment_id=payment_id,
                    wallet_id=UUID(request.wallet_id),
                    idempotency_key=request.idempotency_key,
                    bill_reference=request.bill_reference,
                    amount=request.amount,
                    service_fee=request.fee,
                    total_amount=request.total,
                    status=PaymentStatus.INITIATED.value,
                )
                .on_conflict_do_nothing(constraint="uq_payments_wallet_key")
                .returning(Payment.payment_id)
            ).scalar_one_or_none()
            if inserted is not None:
                session.commit()
                return True, PaymentRecord(payment_id, request.fingerprint(), PaymentStatus.INITIATED)
            row = session.execute(
                select(Payment).where(
                    Payment.wallet_id == UUID(request.wallet_id),
                    Payment.idempotency_key == request.idempotency_key,
                )
            ).scalar_one()
            fingerprint = (str(row.wallet_id), row.bill_reference, row.amount, row.service_fee)
            return False, PaymentRecord(row.payment_id, fingerprint, PaymentStatus(row.status))

    def save_status(self, payment_id: UUID, status: PaymentStatus) -> None:
        with self._session_factory() as session:
            session.execute(
                update(Payment).where(Payment.payment_id == payment_id).values(status=status.value)
            )
            session.commit()