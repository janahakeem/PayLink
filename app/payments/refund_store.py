from uuid import UUID, uuid4

from sqlalchemy import select

from app.accounts_wallet.models import AuditLog, User
from app.payments.domain.lifecycle import PaymentStatus
from app.payments.domain.refund import (
    PaymentSnapshot,
    RefundNotAllowed,
    RefundRequest,
    RefundStatus,
)
from app.payments.models import Payment, RefundRequestRow


class PaymentNotFound(Exception):
    """No payment with this id."""


class RefundNotFound(Exception):
    """No refund request with this id."""


def _to_domain(row: RefundRequestRow) -> RefundRequest:
    return RefundRequest(
        refund_id=row.refund_id,
        payment_id=row.payment_id,
        reason=row.reason,
        status=RefundStatus(row.status),
        requested_at=row.requested_at,
        decided_at=row.decided_at,
        decided_by=row.decided_by,
        decision_reason_code=row.decision_reason_code,
    )


class SqlRefundStore:
    """Implements the RefundStore protocol from app/payments/domain/refund.py."""

    def __init__(self, session_factory) -> None:
        self._session_factory = session_factory

    def get_payment(self, payment_id: UUID) -> PaymentSnapshot:
        with self._session_factory() as session:
            row = session.get(Payment, payment_id)
            if row is None:
                raise PaymentNotFound(str(payment_id))
            return PaymentSnapshot(
                payment_id=row.payment_id,
                wallet_id=row.wallet_id,
                status=PaymentStatus(row.status),
                amount=row.amount,
            )

    def find_for_payment(self, payment_id: UUID) -> RefundRequest | None:
        with self._session_factory() as session:
            row = session.execute(
                select(RefundRequestRow).where(RefundRequestRow.payment_id == payment_id)
            ).scalar_one_or_none()
            return _to_domain(row) if row is not None else None

    def get(self, refund_id: UUID) -> RefundRequest:
        with self._session_factory() as session:
            row = session.get(RefundRequestRow, refund_id)
            if row is None:
                raise RefundNotFound(str(refund_id))
            return _to_domain(row)

    def save(self, refund: RefundRequest) -> None:
        with self._session_factory() as session:
            existing = session.execute(
                select(RefundRequestRow)
                .where(RefundRequestRow.refund_id == refund.refund_id)
                .with_for_update()
            ).scalar_one_or_none()

            if existing is None:
                session.add(
                    RefundRequestRow(
                        refund_id=refund.refund_id,
                        payment_id=refund.payment_id,
                        status=refund.status.value,
                        reason=refund.reason,
                        requested_at=refund.requested_at,
                        decided_at=refund.decided_at,
                        decided_by=refund.decided_by,
                        decision_reason_code=refund.decision_reason_code,
                    )
                )
                session.add(
                    AuditLog(
                        audit_id=uuid4(),
                        actor_id=None,
                        actor_type="CUSTOMER",
                        action="REFUND_REQUESTED",
                        entity_type="REFUND_REQUEST",
                        entity_id=refund.refund_id,
                        reason=refund.reason,
                        after_state={
                            "payment_id": str(refund.payment_id),
                            "status": refund.status.value,
                        },
                    )
                )
            else:
                if existing.status != RefundStatus.PENDING.value:
                    raise RefundNotAllowed("this refund request was already decided")
                before_status = existing.status
                existing.status = refund.status.value
                existing.decided_at = refund.decided_at
                existing.decided_by = refund.decided_by
                existing.decision_reason_code = refund.decision_reason_code

                actor_id = None
                if refund.decided_by is not None:
                    user_exists = session.execute(
                        select(User.user_id).where(User.user_id == refund.decided_by)
                    ).scalar_one_or_none()
                    if user_exists is not None:
                        actor_id = refund.decided_by

                session.add(
                    AuditLog(
                        audit_id=uuid4(),
                        actor_id=actor_id,
                        actor_type="SUPPORT",
                        action=f"REFUND_{refund.status.value}",
                        entity_type="REFUND_REQUEST",
                        entity_id=refund.refund_id,
                        reason=refund.decision_reason_code or refund.reason,
                        before_state={"status": before_status},
                        after_state={
                            "status": refund.status.value,
                            "payment_id": str(refund.payment_id),
                            "decided_by": (
                                str(refund.decided_by)
                                if refund.decided_by is not None
                                else None
                            ),
                        },
                    )
                )
            session.commit()
