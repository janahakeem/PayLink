from datetime import datetime, timedelta
from decimal import Decimal
from unittest.mock import Mock
from uuid import uuid4

from fastapi.testclient import TestClient

from app.biller_integration.adapters.aquaco import AquaCoAdapter
from app.biller_integration.domain.gateway import RoutingBillerGateway
from app.common.domain.clock import CAIRO_TZ
from app.messaging.domain.events import PAYMENT_FINISHED_EVENT, InMemoryEventBus
from app.notifications.domain.consumer import NotificationEventHandler
from app.notifications.domain.dispatcher import NotificationDispatcher, RetryPolicy
from app.notifications.domain.notification import Channel, DeliveryStatus
from app.notifications.domain.service import PaymentNotificationService
from app.payments.adapters.notifier import EventPublishingPaymentNotifier
from app.payments.domain.idempotency import PaymentService
from app.payments.domain.lifecycle import PaymentStatus
from app.payments.domain.pay_bill import PayBillCommand, PayBillService
from mocks.aquaco.app import app as aquaco
from tests.payments.fakes import FakeFeeQuoter, FakeIdempotencyStore, FakeWallet


def test_aquaco_overpayment_releases_hold_and_delivers_reason_to_customer(monkeypatch):
    monkeypatch.setenv("AQUACO_BILL_AMOUNT", "200.00")
    monkeypatch.setenv("AQUACO_FAILURE_MODE", "none")
    customer_id, wallet_id = uuid4(), uuid4()
    wallet = FakeWallet(Decimal("1000.00"))
    store = FakeIdempotencyStore()
    save_status = Mock(wraps=store.save_status)
    monkeypatch.setattr(store, "save_status", save_status)
    bus = InMemoryEventBus(auto_dispatch=False)
    sms = Mock()
    dispatcher = NotificationDispatcher(
        {Channel.SMS: sms, Channel.PUSH: Mock()}, RetryPolicy((timedelta(0),))
    )
    bus.subscribe(
        PAYMENT_FINISHED_EVENT,
        NotificationEventHandler(
            PaymentNotificationService(dispatcher, id_factory=lambda: str(uuid4()))
        ),
    )

    with TestClient(aquaco) as client:
        gateway = RoutingBillerGateway(
            {"AQUACO": AquaCoAdapter("http://aquaco/soap", client=client)}
        )
        service = PayBillService(
            payments=PaymentService(store=store, wallet=wallet, biller=gateway),
            fees=FakeFeeQuoter(Decimal("2.50")),
            notifier=EventPublishingPaymentNotifier(bus),
        )
        result = service.pay(
            PayBillCommand(
                customer_id=customer_id,
                wallet_id=wallet_id,
                biller="AQUACO",
                bill_reference="ACC-55",
                amount=Decimal("250.00"),
                idempotency_key="aqua-overpayment",
                paid_at=datetime.now(CAIRO_TZ),
            )
        )

    assert result.status is PaymentStatus.REFUNDED
    assert [call.args[1] for call in save_status.call_args_list][-2:] == [
        PaymentStatus.FAILED,
        PaymentStatus.REFUNDED,
    ]
    payment_ref = f"PAY-{result.payment_id}"
    assert wallet.hold_calls == [(wallet_id, Decimal("252.50"), payment_ref)]
    assert wallet.released == [payment_ref]
    assert not wallet.held and not wallet.captured
    assert wallet.available == Decimal("1000.00")

    bus.drain()
    sms.send.assert_called_once()
    notification = sms.send.call_args.args[0]
    assert notification.status is DeliveryStatus.DELIVERED
    assert notification.user_id == str(customer_id)
    assert notification.payment_id == str(result.payment_id)
    assert "AQUA-3001" in notification.message
    assert "cannot exceed the outstanding bill" in notification.message
