from datetime import date, datetime, timedelta
from decimal import Decimal
from uuid import UUID, uuid4

from sqlalchemy import select, text

from app.accounts_wallet.models import AuditLog
from app.common.domain.clock import CAIRO_TZ
from app.fees.store import SqlFeeConfigStore
from app.notifications.domain.dispatcher import (
    NotificationDispatcher,
    ProviderError,
    RetryPolicy,
)
from app.notifications.domain.notification import Channel, DeliveryStatus
from app.notifications.store import SqlNotificationStore
from app.payments.adapters.notifier import DispatchingPaymentNotifier
from app.payments.domain.ports import FinalOutcome
from app.payments.models import Payment
from app.reconciliation.domain.service import ReconciliationService
from app.reconciliation.store import (
    SqlPaymentReader,
    SqlReconciliationReportStore,
    SqlUnknownPaymentResolver,
)
from tests.payments.fakes import FakeWallet


def test_seeded_fee_rules_work_and_update_in_postgres(session_factory):
    store = SqlFeeConfigStore(session_factory)
    paid_at = datetime(2026, 12, 10, 12, 0, tzinfo=CAIRO_TZ)

    calc = store.build_calculator()
    assert calc.calculate_fee("ElectroCo", Decimal("350.00"), paid_at) == Decimal(
        "2.50"
    )
    assert calc.calculate_fee("TopUpNet", Decimal("100.00"), paid_at) == Decimal("1.50")
    assert calc.calculate_fee("NetCo", Decimal("250.00"), paid_at) == Decimal("4.00")

    store.set_promotion("ElectroCo", date(2026, 12, 10), date(2026, 12, 12))
    assert store.build_calculator().calculate_fee(
        "ElectroCo", Decimal("350.00"), paid_at
    ) == Decimal("0.00")


def test_notification_store_persists_with_real_payment_in_postgres(
    engine, session_factory, make_wallet
):
    wallet_id = make_wallet(available=Decimal("500.00"))
    with engine.connect() as conn:
        user_id = conn.execute(
            text("SELECT user_id FROM wallets WHERE wallet_id = :w"),
            {"w": wallet_id},
        ).scalar_one()

    payment_id = uuid4()
    with session_factory() as session:
        session.add(
            Payment(
                payment_id=payment_id,
                wallet_id=wallet_id,
                service_id=UUID("00000000-0000-0000-0000-000000000211"),
                idempotency_key=str(uuid4()),
                bill_reference="METER-1",
                amount=Decimal("350.00"),
                service_fee=Decimal("2.50"),
                total_amount=Decimal("352.50"),
                status="COMPLETED",
            )
        )
        session.commit()

    class FailingSms:
        def send(self, notification):
            raise ProviderError("down")

    class WorkingPush:
        def send(self, notification):
            return None

    store = SqlNotificationStore(session_factory)
    dispatcher = NotificationDispatcher(
        {Channel.SMS: FailingSms(), Channel.PUSH: WorkingPush()},
        RetryPolicy((timedelta(0), timedelta(0), timedelta(0))),
        sleep=lambda _: None,
        store=store,
    )
    notifier = DispatchingPaymentNotifier(dispatcher)
    notifier.payment_finished(
        user_id, payment_id, FinalOutcome.COMPLETED, Decimal("350.00"), ""
    )

    saved = {n.channel: n for n in store.list_for_payment(payment_id)}
    assert saved[Channel.SMS].status is DeliveryStatus.UNDELIVERED
    assert saved[Channel.SMS].attempt_count == 4
    assert saved[Channel.PUSH].status is DeliveryStatus.DELIVERED


def test_reconciliation_sql_adapters_end_to_end_in_postgres(
    session_factory, make_wallet
):
    wallet_id = make_wallet(available=Decimal("500.00"))
    fake_wallet = FakeWallet(Decimal("500.00"))
    created = datetime(2026, 12, 10, 12, 0, tzinfo=CAIRO_TZ)
    payment_id = uuid4()
    payment_ref = f"PAY-{payment_id}"
    fake_wallet.hold(wallet_id, Decimal("352.50"), payment_ref)

    with session_factory() as session:
        session.add(
            Payment(
                payment_id=payment_id,
                wallet_id=wallet_id,
                service_id=UUID("00000000-0000-0000-0000-000000000211"),
                idempotency_key=str(uuid4()),
                bill_reference="METER-1",
                amount=Decimal("350.00"),
                service_fee=Decimal("2.50"),
                total_amount=Decimal("352.50"),
                status="UNKNOWN",
                unknown_since=created,
                created_at=created,
                updated_at=created,
            )
        )
        session.commit()

    csv_text = f"{payment_ref},350.00,2026-12-10\nTOTAL,1,350.00\n"
    service = ReconciliationService(
        payments=SqlPaymentReader(session_factory),
        resolver=SqlUnknownPaymentResolver(session_factory, fake_wallet),
        reports=SqlReconciliationReportStore(session_factory),
    )

    first = service.run("ElectroCo", date(2026, 12, 10), csv_text)
    second = service.run("ElectroCo", date(2026, 12, 10), csv_text)

    assert second == first
    assert payment_ref in fake_wallet.captured
    with session_factory() as session:
        assert session.get(Payment, payment_id).status == "COMPLETED"
        audits = session.execute(select(AuditLog)).scalars().all()
        assert len(audits) == 1
        assert audits[0].reason == "SETTLEMENT_CONFIRMED"
