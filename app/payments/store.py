from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert

from app.accounts_wallet.models import Wallet
from app.payments.domain.lifecycle import PaymentStatus
from app.payments.domain.ports import PaymentRecord, PaymentRequest, UnknownItem
from app.payments.models import Payment, PaymentStateChange


def _record_change(session, payment_id: UUID, from_status, to_status: str, reason: str) -> None:
    session.add(
        PaymentStateChange(
            change_id=uuid4(),
            payment_id=payment_id,
            from_status=from_status,
            to_status=to_status,
            reason=reason,
        )
    )


class SqlIdempotencyStore:
    """Real store. The UNIQUE constraint decides which of several simultaneous inserts wins."""

    def __init__(self, session_factory) -> None:
        self._session_factory = session_factory

    def get_or_reserve(
        self, request: PaymentRequest, payment_id: UUID
    ) -> tuple[bool, PaymentRecord]:
        with self._session_factory() as session:
            inserted = session.execute(
                insert(Payment)
                .values(
                    payment_id=payment_id,
                    wallet_id=request.wallet_id,
                    agent_id=request.agent_id,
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
                _record_change(session, payment_id, None, PaymentStatus.INITIATED.value, "PAYMENT_CREATED")
                session.commit()
                return True, PaymentRecord(
                    payment_id, request.fingerprint(), PaymentStatus.INITIATED
                )
            row = session.execute(
                select(Payment).where(
                    Payment.wallet_id == request.wallet_id,
                    Payment.idempotency_key == request.idempotency_key,
                )
            ).scalar_one()
            fingerprint = (row.wallet_id, row.bill_reference, row.amount, row.service_fee)
            return False, PaymentRecord(
                row.payment_id, fingerprint, PaymentStatus(row.status)
            )

    def save_status(self, payment_id: UUID, status: PaymentStatus, reason: str = "STATE_CHANGED") -> None:
        with self._session_factory() as session:
            current = session.execute(
                select(Payment.status).where(Payment.payment_id == payment_id).with_for_update()
            ).scalar_one()
            session.execute(
                update(Payment).where(Payment.payment_id == payment_id).values(status=status.value)
            )
            _record_change(session, payment_id, current, status.value, reason)
            session.commit()

    def mark_unknown(self, payment_id: UUID, at: datetime) -> None:
        with self._session_factory() as session:
            current = session.execute(
                select(Payment.status).where(Payment.payment_id == payment_id).with_for_update()
            ).scalar_one()
            session.execute(
                update(Payment)
                .where(Payment.payment_id == payment_id)
                .values(status=PaymentStatus.UNKNOWN.value, unknown_since=at)
            )
            _record_change(session, payment_id, current, PaymentStatus.UNKNOWN.value, "BILLER_NO_ANSWER")
            session.commit()

    def list_unknown(self) -> list[UnknownItem]:
        with self._session_factory() as session:
            rows = (
                session.execute(
                    select(Payment, Wallet.user_id)
                    .outerjoin(Wallet, Payment.wallet_id == Wallet.wallet_id)
                    .where(Payment.status == PaymentStatus.UNKNOWN.value)
                )
                .all()
            )
            return [
                UnknownItem(
                    payment_id=row.payment_id,
                    payment_ref=f"PAY-{row.payment_id}",
                    wallet_id=row.wallet_id,
                    customer_id=user_id,
                    amount=row.amount,
                    fee=row.service_fee,
                    unknown_since=row.unknown_since,
                    retry_count=row.retry_count,
                    agent_id=row.agent_id,
                )
                for row, user_id in rows
            ]

    def save_retry(self, payment_id: UUID, retry_count: int) -> None:
        with self._session_factory() as session:
            session.execute(
                update(Payment)
                .where(Payment.payment_id == payment_id)
                .values(retry_count=retry_count)
            )
            session.commit()