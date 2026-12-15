"""Standalone RabbitMQ consumer worker for settlement reconciliation."""

from __future__ import annotations

import logging
import os

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.accounts_wallet.domain.service import WalletService
from app.fees.domain.payout import CommissionPayoutService
from app.fees.store import SqlFeeConfigStore
from app.messaging.domain.events import (
    RECONCILIATION_REQUESTED_EVENT,
    EventPublisher,
)
from app.messaging.rabbitmq import RabbitMQEventBus
from app.reconciliation.domain.events import ReconciliationEventHandler
from app.reconciliation.domain.service import ReconciliationService
from app.reconciliation.store import (
    SqlPaymentReader,
    SqlReconciliationReportStore,
    SqlUnknownPaymentResolver,
)

RECONCILIATION_QUEUE = "paylink.reconciliation"
DEFAULT_DATABASE_URL = "postgresql+psycopg://paylink:paylink_dev@localhost:5432/paylink"


def build_reconciliation_handler(
    database_url: str | None = None,
    publisher: EventPublisher | None = None,
) -> ReconciliationEventHandler:
    db_url = database_url or os.getenv("DATABASE_URL", DEFAULT_DATABASE_URL)
    engine = create_engine(db_url)
    session_factory = sessionmaker(bind=engine)

    wallet = WalletService(engine)
    fee_calculator = SqlFeeConfigStore(session_factory).build_calculator()
    commission_payout = CommissionPayoutService(fee_calculator, wallet)
    service = ReconciliationService(
        payments=SqlPaymentReader(session_factory),
        resolver=SqlUnknownPaymentResolver(
            session_factory, wallet, commission_payout=commission_payout
        ),
        reports=SqlReconciliationReportStore(session_factory),
    )
    return ReconciliationEventHandler(service, publisher=publisher)


def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )
    bus = RabbitMQEventBus()
    handler = build_reconciliation_handler(publisher=bus)
    bus.consume(
        queue_name=RECONCILIATION_QUEUE,
        routing_keys=[RECONCILIATION_REQUESTED_EVENT],
        handler=handler,
    )


if __name__ == "__main__":  # pragma: no cover
    main()

    