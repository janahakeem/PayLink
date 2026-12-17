"""PostgreSQL adapter for biller_callbacks and transactional callback resolution."""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import func, select, update

from app.accounts_wallet.models import AuditLog, Wallet
from app.billers.models import Biller, BillerCallback, BillerService
from app.payments.domain.callbacks import CallbackPaymentRecord
from app.payments.domain.lifecycle import PaymentStatus
from app.payments.models import Payment, PaymentStateChange


class SqlCallbackStore:
    """Implements CallbackStore against PostgreSQL biller_callbacks, payments, and audit_logs."""

    def __init__(self, session_factory) -> None:
        self._session_factory = session_factory

    def get_biller_id(self, biller_code: str) -> UUID | None:
        normalized = biller_code.strip().upper()
        with self._session_factory() as session:
            return session.execute(
                select(Biller.biller_id).where(func.upper(Biller.code) == normalized)
            ).scalar_one_or_none()

    def has_event(self, biller_id: UUID, event_id: str) -> bool:
        with self._session_factory() as session:
            found = session.execute(
                select(BillerCallback.callback_id).where(
                    BillerCallback.biller_id == biller_id,
                    BillerCallback.event_id == event_id,
                )
            ).scalar_one_or_none()
            return found is not None

    def log_duplicate(
        self,
        biller_code: str,
        biller_id: UUID,
        event_id: str,
        payment_id: UUID,
        payload: dict[str, Any],
    ) -> None:
        with self._session_factory() as session:
            session.add(
                AuditLog(
                    actor_id=None,
                    actor_type=f"SYSTEM:BillerCallback:{biller_code.upper()}",
                    action="CALLBACK_DUPLICATE_IGNORED",
                    entity_type="PAYMENT",
                    entity_id=payment_id,
                    reason="DUPLICATE_CALLBACK",
                    after_state={
                        "biller_id": str(biller_id),
                        "event_id": event_id,
                        "payload": payload,
                    },
                )
            )
            session.commit()

    def get_payment_for_update(self, payment_id: UUID) -> CallbackPaymentRecord | None:
        with self._session_factory() as session:
            row = session.execute(
                select(Payment, Wallet.user_id, BillerService.biller_id)
                .outerjoin(Wallet, Payment.wallet_id == Wallet.wallet_id)
                .outerjoin(BillerService, Payment.service_id == BillerService.service_id)
                .where(Payment.payment_id == payment_id)
            ).first()
            if row is None:
                return None
            payment, user_id, biller_id = row
            return CallbackPaymentRecord(
                payment_id=payment.payment_id,
                biller_id=biller_id,
                wallet_id=payment.wallet_id,
                customer_id=user_id or payment.wallet_id,
                agent_id=payment.agent_id,
                amount=payment.amount,
                service_fee=payment.service_fee,
                status=PaymentStatus(payment.status),
            )

    def record_conflict(
        self,
        biller_code: str,
        biller_id: UUID,
        event_id: str,
        payment_id: UUID,
        payload: dict[str, Any],
        incoming_status: str,
        current_status: PaymentStatus,
    ) -> None:
        with self._session_factory() as session:
            session.add(
                BillerCallback(
                    callback_id=uuid4(),
                    biller_id=biller_id,
                    event_id=event_id,
                    payment_id=payment_id,
                    payload=payload,
                    processing_status="FAILED",
                )
            )
            session.add(
                AuditLog(
                    actor_id=None,
                    actor_type=f"SYSTEM:BillerCallback:{biller_code.upper()}",
                    action="CALLBACK_CONFLICT",
                    entity_type="PAYMENT",
                    entity_id=payment_id,
                    reason=f"CONFLICTING_CALLBACK_{incoming_status.upper()}",
                    before_state={"status": current_status.value},
                    after_state={
                        "preserved_status": current_status.value,
                        "incoming_status": incoming_status,
                        "event_id": event_id,
                    },
                )
            )
            session.commit()

    def apply_resolution(
        self,
        biller_code: str,
        biller_id: UUID,
        event_id: str,
        payment_id: UUID,
        payload: dict[str, Any],
        from_status: PaymentStatus,
        transitions: list[tuple[PaymentStatus, str]],
        final_status: PaymentStatus,
        audit_reason: str,
        occurred_at: datetime,
    ) -> None:
        with self._session_factory() as session:
            session.execute(
                select(Payment.status)
                .where(Payment.payment_id == payment_id)
                .with_for_update()
            ).scalar_one()
            session.execute(
                update(Payment)
                .where(Payment.payment_id == payment_id)
                .values(
                    status=final_status.value,
                    unknown_since=None,
                    updated_at=occurred_at,
                )
            )
            prev = from_status.value
            for next_status, reason in transitions:
                session.add(
                    PaymentStateChange(
                        change_id=uuid4(),
                        payment_id=payment_id,
                        from_status=prev,
                        to_status=next_status.value,
                        reason=reason[:60],
                    )
                )
                prev = next_status.value

            session.add(
                BillerCallback(
                    callback_id=uuid4(),
                    biller_id=biller_id,
                    event_id=event_id,
                    payment_id=payment_id,
                    payload=payload,
                    processing_status="PROCESSED",
                )
            )
            session.add(
                AuditLog(
                    actor_id=None,
                    actor_type=f"SYSTEM:BillerCallback:{biller_code.upper()}",
                    action="CALLBACK_PROCESSED",
                    entity_type="PAYMENT",
                    entity_id=payment_id,
                    reason=audit_reason,
                    before_state={"status": from_status.value},
                    after_state={"status": final_status.value, "event_id": event_id},
                )
            )
            session.commit()
