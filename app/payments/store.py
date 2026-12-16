from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert

from app.accounts_wallet.models import AuditLog, Wallet
from app.billers.models import Biller, BillerService
from app.payments.domain.lifecycle import InvalidTransition, PaymentStatus, transition
from app.payments.domain.ports import PaymentRecord, PaymentRequest, UnknownItem
from app.payments.models import Payment, PaymentStateChange

_VALID_PAIR_EVENTS = {
    (PaymentStatus.INITIATED, PaymentStatus.FUNDS_HELD): "funds_ok",
    (PaymentStatus.INITIATED, PaymentStatus.REJECTED): "checks_failed",
    (PaymentStatus.FUNDS_HELD, PaymentStatus.SENT_TO_BILLER): "sent_to_biller",
    (PaymentStatus.SENT_TO_BILLER, PaymentStatus.COMPLETED): "biller_confirmed",
    (PaymentStatus.SENT_TO_BILLER, PaymentStatus.FAILED): "biller_refused",
    (PaymentStatus.SENT_TO_BILLER, PaymentStatus.UNKNOWN): "timeout",
    (PaymentStatus.UNKNOWN, PaymentStatus.COMPLETED): "biller_confirmed",
    (PaymentStatus.UNKNOWN, PaymentStatus.FAILED): "biller_refused",
    (PaymentStatus.FAILED, PaymentStatus.REFUNDED): "hold_released",
}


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
                    service_id=request.service_id,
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
                    payment_id,
                    request.fingerprint(),
                    PaymentStatus.INITIATED,
                    service_id=request.service_id,
                )
            row = session.execute(
                select(Payment).where(
                    Payment.wallet_id == request.wallet_id,
                    Payment.idempotency_key == request.idempotency_key,
                )
            ).scalar_one()
            fingerprint = (row.wallet_id, row.bill_reference, row.amount, row.service_fee)
            return False, PaymentRecord(
                row.payment_id,
                fingerprint,
                PaymentStatus(row.status),
                service_id=row.service_id,
            )

    def save_transition(
        self, payment_id: UUID, to_status: PaymentStatus, reason: str = "STATE_CHANGED"
    ) -> None:
        with self._session_factory() as session:
            current_raw = session.execute(
                select(Payment.status).where(Payment.payment_id == payment_id).with_for_update()
            ).scalar_one()
            current = PaymentStatus(current_raw)
            event = _VALID_PAIR_EVENTS.get((current, to_status))
            if event is None:
                raise InvalidTransition(f"{current.value} cannot transition to {to_status.value}")
            transition(current, event)
            values: dict = {"status": to_status.value, "updated_at": func.now()}
            if current is PaymentStatus.UNKNOWN and to_status is not PaymentStatus.UNKNOWN:
                values["unknown_since"] = None
            session.execute(
                update(Payment).where(Payment.payment_id == payment_id).values(**values)
            )
            _record_change(session, payment_id, current_raw, to_status.value, reason[:60])
            session.commit()

    def save_status(self, payment_id: UUID, status: PaymentStatus, reason: str = "STATE_CHANGED") -> None:
        with self._session_factory() as session:
            current = session.execute(
                select(Payment.status).where(Payment.payment_id == payment_id).with_for_update()
            ).scalar_one()
            session.execute(
                update(Payment)
                .where(Payment.payment_id == payment_id)
                .values(status=status.value, updated_at=func.now())
            )
            _record_change(session, payment_id, current, status.value, reason[:60])
            session.commit()

    def mark_unknown(self, payment_id: UUID, at: datetime) -> None:
        with self._session_factory() as session:
            current = session.execute(
                select(Payment.status).where(Payment.payment_id == payment_id).with_for_update()
            ).scalar_one()
            if current != PaymentStatus.SENT_TO_BILLER.value:
                raise InvalidTransition(f"{current} cannot transition to UNKNOWN")
            transition(PaymentStatus(current), "timeout")
            session.execute(
                update(Payment)
                .where(Payment.payment_id == payment_id)
                .values(
                    status=PaymentStatus.UNKNOWN.value,
                    unknown_since=at,
                    updated_at=func.now(),
                )
            )
            _record_change(session, payment_id, current, PaymentStatus.UNKNOWN.value, "BILLER_NO_ANSWER")
            session.commit()

    def list_unknown(self) -> list[UnknownItem]:
        with self._session_factory() as session:
            rows = (
                session.execute(
                    select(Payment, Wallet.user_id, Biller.code)
                    .outerjoin(Wallet, Payment.wallet_id == Wallet.wallet_id)
                    .outerjoin(BillerService, Payment.service_id == BillerService.service_id)
                    .outerjoin(Biller, BillerService.biller_id == Biller.biller_id)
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
                    biller_code=biller_code or "",
                    bill_reference=row.bill_reference,
                )
                for row, user_id, biller_code in rows
            ]

    def list_stale_sent_to_biller(self, cutoff: datetime) -> list[UUID]:
        with self._session_factory() as session:
            return list(
                session.execute(
                    select(Payment.payment_id).where(
                        Payment.status == PaymentStatus.SENT_TO_BILLER.value,
                        Payment.updated_at <= cutoff,
                    )
                )
                .scalars()
                .all()
            )

    def save_retry(self, payment_id: UUID, retry_count: int) -> None:
        with self._session_factory() as session:
            session.execute(
                update(Payment)
                .where(Payment.payment_id == payment_id)
                .values(retry_count=retry_count, updated_at=func.now())
            )
            session.add(
                AuditLog(
                    actor_id=None,
                    actor_type="SYSTEM:RetryScheduler",
                    action="PAYMENT_RETRY_TIMEOUT",
                    entity_type="PAYMENT",
                    entity_id=payment_id,
                    reason="TIMEOUT_REQUERY",
                    after_state={"retry_count": retry_count},
                )
            )
            session.commit()