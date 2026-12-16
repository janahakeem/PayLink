"""Dependencies for the payment endpoints.

get_biller_port returns 503 until member 3's adapter exists. Tests replace it.
get_payment_notifier logs until the event-bus publisher is wired.
"""

import logging
from uuid import UUID

from fastapi import HTTPException, status

from app.payments.domain.ports import FinalOutcome

logger = logging.getLogger(__name__)


def get_biller_port():
    raise HTTPException(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        detail="Biller integration is not available yet",
    )


class LoggingPaymentNotifier:
    def payment_finished(self, customer_id: UUID, payment_id: UUID, outcome: FinalOutcome, amount, reason: str) -> None:
        logger.info("payment %s finished as %s for customer %s", payment_id, outcome.value, customer_id)


def get_payment_notifier() -> LoggingPaymentNotifier:
    return LoggingPaymentNotifier()