"""Tests for wiring authenticated agent payments and 40% commission across completion paths."""

from datetime import datetime, timedelta
from decimal import Decimal
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.payments.router as payments_router
from app.accounts_wallet.models import AuditLog, User, Wallet
from app.billers.models import Biller, BillerService
from app.common.deps import get_session_factory, get_wallet_port
from app.common.domain.clock import CAIRO_TZ
from app.fees.config import load_fee_config
from app.fees.domain.fee_calculator import FeeCalculator
from app.fees.domain.payout import CommissionPayoutService
from app.fees.models import FeePromotion, FeeRule
from app.fees.store import SqlFeeConfigStore
from app.main import app
from app.payments.deps import get_biller_port, get_payment_notifier
from app.payments.domain.idempotency import PaymentService
from app.payments.domain.lifecycle import PaymentStatus
from app.payments.domain.ports import (
    BillerOutcome,
    PaymentRecord,
    PaymentRequest,
    UnknownItem,
)
from app.payments.domain.recovery import RecoveryService
from app.payments.models import Payment, PaymentStateChange
from app.payments.store import SqlIdempotencyStore
from app.reconciliation.domain.report import ResolutionInstruction
from app.reconciliation.store import SqlUnknownPaymentResolver
from tests.payments.fakes import FakeBiller, FakeIdempotencyStore, FakeNotifier, FakeWallet

T0 = datetime(2026, 12, 10, 10, 0, 0, tzinfo=CAIRO_TZ)


@compiles(PG_UUID, "sqlite")
def _compile_pg_uuid_sqlite(type_, compiler, **kw):
    return "CHAR(36)"


@compiles(JSONB, "sqlite")
def _compile_jsonb_sqlite(type_, compiler, **kw):
    return "TEXT"


class SqlitePaymentStore:
    """Minimal SQLite-backed IdempotencyStore for exercising POST /api/v1/payments."""

    def __init__(self, session_factory) -> None:
        self._session_factory = session_factory

    def get_or_reserve(
        self, request: PaymentRequest, payment_id: UUID
    ) -> tuple[bool, PaymentRecord]:
        with self._session_factory() as session:
            existing = session.execute(
                select(Payment).where(
                    Payment.wallet_id == request.wallet_id,
                    Payment.idempotency_key == request.idempotency_key,
                )
            ).scalar_one_or_none()
            if existing is not None:
                fp = (
                    existing.wallet_id,
                    existing.bill_reference,
                    existing.amount,
                    existing.service_fee,
                )
                return False, PaymentRecord(
                    existing.payment_id, fp, PaymentStatus(existing.status)
                )

            session.add(
                Payment(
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
            )
            session.commit()
            return True, PaymentRecord(
                payment_id, request.fingerprint(), PaymentStatus.INITIATED
            )

    def save_status(self, payment_id: UUID, status: PaymentStatus) -> None:
        with self._session_factory() as session:
            row = session.get(Payment, payment_id)
            row.status = status.value
            session.commit()

    def mark_unknown(self, payment_id: UUID, at: datetime) -> None:
        with self._session_factory() as session:
            row = session.get(Payment, payment_id)
            row.status = PaymentStatus.UNKNOWN.value
            row.unknown_since = at
            session.commit()

    def list_unknown(self) -> list[UnknownItem]:
        return []

    def save_retry(self, payment_id: UUID, retry_count: int) -> None:
        pass


@pytest.fixture
def commission_api_env(monkeypatch):
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    for table in (
        User.__table__,
        Wallet.__table__,
        Biller.__table__,
        BillerService.__table__,
        AuditLog.__table__,
        FeeRule.__table__,
        FeePromotion.__table__,
        Payment.__table__,
        PaymentStateChange.__table__,
    ):
        table.create(engine)
    factory = sessionmaker(bind=engine)
    SqlFeeConfigStore(factory).upsert_rule(
        "ElectroCo", "electricity", "fixed", Decimal("2.50")
    )

    agent_id = uuid4()
    agent_wallet_id = uuid4()
    customer_id = uuid4()
    customer_wallet_id = uuid4()

    with factory() as session:
        session.add(
            User(
                user_id=agent_id,
                full_name="Agent One",
                phone_number="01000000010",
                national_id="29901010000010",
                password_hash="hash",
                role="AGENT",
            )
        )
        session.add(Wallet(wallet_id=agent_wallet_id, user_id=agent_id))
        session.add(
            User(
                user_id=customer_id,
                full_name="Customer One",
                phone_number="01000000011",
                national_id="29901010000011",
                password_hash="hash",
                role="CUSTOMER",
            )
        )
        session.add(Wallet(wallet_id=customer_wallet_id, user_id=customer_id))
        session.commit()

    wallet = FakeWallet(Decimal("10000.00"))
    biller = FakeBiller(BillerOutcome.CONFIRMED)

    def _build_service(biller_port, clock=None, session_factory=None, engine=None):
        return PaymentService(
            store=SqlitePaymentStore(session_factory or factory),
            wallet=wallet,
            biller=biller_port,
            clock=clock or (lambda: T0),
        )

    monkeypatch.setattr(payments_router, "build_payment_service", _build_service)
    app.dependency_overrides[get_session_factory] = lambda: factory
    app.dependency_overrides[get_biller_port] = lambda: biller
    app.dependency_overrides[get_wallet_port] = lambda: wallet
    app.dependency_overrides[get_payment_notifier] = FakeNotifier

    client = TestClient(app)
    yield (
        client,
        factory,
        wallet,
        biller,
        agent_id,
        agent_wallet_id,
        customer_id,
        customer_wallet_id,
    )
    app.dependency_overrides.clear()
    engine.dispose()


def test_agent_payment_debits_agent_wallet_and_pays_forty_percent_commission_once(
    commission_api_env,
):
    (
        client,
        factory,
        wallet,
        _,
        agent_id,
        agent_wallet_id,
        customer_id,
        customer_wallet_id,
    ) = commission_api_env

    # Even if customer_wallet_id is passed in body, an authenticated agent's own
    # wallet must be debited and receive the 40% commission.
    resp = client.post(
        "/api/v1/payments",
        json={
            "wallet_id": str(customer_wallet_id),
            "customer_id": str(customer_id),
            "biller_code": "ElectroCo",
            "bill_reference": "METER-200",
            "amount": "350.00",
        },
        headers={
            "Idempotency-Key": "comm-agent-1",
            "X-Actor-Role": "AGENT",
            "X-Actor-Id": str(agent_id),
        },
    )

    assert resp.status_code == 201
    data = resp.json()
    assert data["status"] == "COMPLETED"
    payment_id = UUID(data["payment_id"])

    with factory() as session:
        saved = session.get(Payment, payment_id)
        assert saved is not None
        assert saved.agent_id == agent_id
        assert saved.wallet_id == agent_wallet_id

    assert wallet.hold_calls == [
        (agent_wallet_id, Decimal("352.50"), f"PAY-{payment_id}")
    ]
    assert wallet.credits == [
        (agent_wallet_id, Decimal("1.00"), "COMMISSION", f"COMM-{payment_id}")
    ]

    # Replay must not double-credit commission.
    replay = client.post(
        "/api/v1/payments",
        json={
            "wallet_id": str(customer_wallet_id),
            "customer_id": str(customer_id),
            "biller_code": "ElectroCo",
            "bill_reference": "METER-200",
            "amount": "350.00",
        },
        headers={
            "Idempotency-Key": "comm-agent-1",
            "X-Actor-Role": "AGENT",
            "X-Actor-Id": str(agent_id),
        },
    )
    assert replay.status_code == 200
    assert replay.json()["replayed"] is True
    assert len(wallet.credits) == 1


def test_agent_id_in_body_is_ignored_and_customer_earns_no_commission(
    commission_api_env,
):
    (
        client,
        factory,
        wallet,
        _,
        agent_id,
        _,
        customer_id,
        customer_wallet_id,
    ) = commission_api_env

    resp = client.post(
        "/api/v1/payments",
        json={
            "wallet_id": str(customer_wallet_id),
            "customer_id": str(customer_id),
            "agent_id": str(agent_id),
            "biller_code": "ElectroCo",
            "bill_reference": "METER-201",
            "amount": "350.00",
        },
        headers={"Idempotency-Key": "comm-cust-1"},
    )

    assert resp.status_code == 201
    payment_id = UUID(resp.json()["payment_id"])
    with factory() as session:
        saved = session.get(Payment, payment_id)
        assert saved is not None
        assert saved.agent_id is None
        assert saved.wallet_id == customer_wallet_id

    assert wallet.credits == []


def test_non_agent_user_with_agent_role_header_is_rejected(commission_api_env):
    (
        client,
        _,
        wallet,
        _,
        _,
        _,
        customer_id,
        customer_wallet_id,
    ) = commission_api_env

    resp = client.post(
        "/api/v1/payments",
        json={
            "wallet_id": str(customer_wallet_id),
            "customer_id": str(customer_id),
            "biller_code": "ElectroCo",
            "bill_reference": "METER-202",
            "amount": "350.00",
        },
        headers={
            "Idempotency-Key": "comm-spoof-1",
            "X-Actor-Role": "AGENT",
            "X-Actor-Id": str(customer_id),
        },
    )

    assert resp.status_code == 403
    assert wallet.hold_calls == []
    assert wallet.credits == []


def test_agent_non_completed_payment_via_api_earns_no_commission(commission_api_env):
    (
        client,
        _,
        wallet,
        biller,
        agent_id,
        _,
        customer_id,
        _,
    ) = commission_api_env

    biller.outcome = BillerOutcome.REFUSED
    refused = client.post(
        "/api/v1/payments",
        json={
            "customer_id": str(customer_id),
            "biller_code": "ElectroCo",
            "bill_reference": "METER-203",
            "amount": "350.00",
        },
        headers={
            "Idempotency-Key": "comm-agent-refused",
            "X-Actor-Role": "AGENT",
            "X-Actor-Id": str(agent_id),
        },
    )
    assert refused.status_code == 201
    assert refused.json()["status"] == "REFUNDED"
    assert wallet.credits == []

    biller.outcome = BillerOutcome.TIMEOUT
    unknown = client.post(
        "/api/v1/payments",
        json={
            "customer_id": str(customer_id),
            "biller_code": "ElectroCo",
            "bill_reference": "METER-204",
            "amount": "350.00",
        },
        headers={
            "Idempotency-Key": "comm-agent-unknown",
            "X-Actor-Role": "AGENT",
            "X-Actor-Id": str(agent_id),
        },
    )
    assert unknown.status_code == 201
    assert unknown.json()["status"] == "UNKNOWN"
    assert wallet.credits == []


def test_recovery_retry_credits_agent_commission_once_only_when_completed():
    wallet = FakeWallet(Decimal("10000.00"))
    store = FakeIdempotencyStore()
    biller = FakeBiller(BillerOutcome.TIMEOUT)
    calculator = FeeCalculator(load_fee_config())
    payout = CommissionPayoutService(calculator, wallet)
    payments = PaymentService(store=store, wallet=wallet, biller=biller, clock=lambda: T0)
    recovery = RecoveryService(
        store=store, wallet=wallet, biller=biller, commission_payout=payout
    )

    agent_id = uuid4()
    agent_wallet = uuid4()
    customer_wallet = uuid4()

    agent_res = payments.submit(
        PaymentRequest(
            wallet_id=agent_wallet,
            bill_reference="ELEC-REC-1",
            amount=Decimal("350.00"),
            fee=Decimal("2.50"),
            idempotency_key="rec-agent-1",
            agent_id=agent_id,
        )
    )
    customer_res = payments.submit(
        PaymentRequest(
            wallet_id=customer_wallet,
            bill_reference="ELEC-REC-2",
            amount=Decimal("350.00"),
            fee=Decimal("2.50"),
            idempotency_key="rec-cust-1",
            agent_id=None,
        )
    )
    agent_fail_res = payments.submit(
        PaymentRequest(
            wallet_id=agent_wallet,
            bill_reference="ELEC-REC-3",
            amount=Decimal("350.00"),
            fee=Decimal("2.50"),
            idempotency_key="rec-agent-fail",
            agent_id=agent_id,
        )
    )
    assert wallet.credits == []

    biller.query_answers = [
        BillerOutcome.CONFIRMED,
        BillerOutcome.CONFIRMED,
        BillerOutcome.REFUSED,
    ]
    assert recovery.run_due(T0 + timedelta(minutes=1)) == 3
    assert store.current_status(agent_res.payment_id) is PaymentStatus.COMPLETED
    assert store.current_status(customer_res.payment_id) is PaymentStatus.COMPLETED
    assert store.current_status(agent_fail_res.payment_id) is PaymentStatus.REFUNDED

    assert wallet.credits == [
        (agent_wallet, Decimal("1.00"), "COMMISSION", f"COMM-{agent_res.payment_id}")
    ]
    # Repeated run or duplicate award on another path never double-credits.
    assert recovery.run_due(T0 + timedelta(minutes=5)) == 0
    payout.award_if_eligible(
        agent_wallet_id=agent_wallet,
        payment_id=agent_res.payment_id,
        status=PaymentStatus.COMPLETED.value,
        fee=Decimal("2.50"),
    )
    assert len(wallet.credits) == 1


def test_reconciliation_credits_agent_commission_once_only_when_completed(
    commission_api_env,
):
    _, factory, wallet, _, agent_id, agent_wallet_id, _, customer_wallet_id = (
        commission_api_env
    )
    calculator = FeeCalculator(load_fee_config())
    payout = CommissionPayoutService(calculator, wallet)
    resolver = SqlUnknownPaymentResolver(
        factory, wallet, clock=lambda: T0, commission_payout=payout
    )

    agent_pay_id = uuid4()
    agent_fail_id = uuid4()
    cust_pay_id = uuid4()
    for pid, wid, aid in (
        (agent_pay_id, agent_wallet_id, agent_id),
        (agent_fail_id, agent_wallet_id, agent_id),
        (cust_pay_id, customer_wallet_id, None),
    ):
        wallet.hold(wid, Decimal("352.50"), f"PAY-{pid}")
        with factory() as session:
            session.add(
                Payment(
                    payment_id=pid,
                    wallet_id=wid,
                    agent_id=aid,
                    idempotency_key=f"recon-{pid}",
                    bill_reference="METER-REC",
                    amount=Decimal("350.00"),
                    service_fee=Decimal("2.50"),
                    total_amount=Decimal("352.50"),
                    status=PaymentStatus.UNKNOWN.value,
                    unknown_since=T0,
                )
            )
            session.commit()

    resolver.resolve(
        ResolutionInstruction(f"PAY-{agent_pay_id}", "COMPLETED", "SETTLEMENT_CONFIRMED")
    )
    resolver.resolve(
        ResolutionInstruction(f"PAY-{agent_fail_id}", "FAILED", "SETTLEMENT_NOT_FOUND")
    )
    resolver.resolve(
        ResolutionInstruction(f"PAY-{cust_pay_id}", "COMPLETED", "SETTLEMENT_CONFIRMED")
    )
    # Re-resolving must not pay again.
    resolver.resolve(
        ResolutionInstruction(f"PAY-{agent_pay_id}", "COMPLETED", "SETTLEMENT_CONFIRMED")
    )

    assert wallet.credits == [
        (agent_wallet_id, Decimal("1.00"), "COMMISSION", f"COMM-{agent_pay_id}")
    ]


def test_sql_store_list_unknown_supplies_agent_id(commission_api_env):
    _, factory, _, _, agent_id, agent_wallet_id, _, _ = commission_api_env
    payment_id = uuid4()
    with factory() as session:
        session.add(
            Payment(
                payment_id=payment_id,
                wallet_id=agent_wallet_id,
                agent_id=agent_id,
                idempotency_key="sql-unknown-agent-1",
                bill_reference="METER-998",
                amount=Decimal("100.00"),
                service_fee=Decimal("2.50"),
                total_amount=Decimal("102.50"),
                status=PaymentStatus.UNKNOWN.value,
                unknown_since=T0,
            )
        )
        session.commit()

    items = SqlIdempotencyStore(factory).list_unknown()
    assert len(items) == 1
    assert items[0].payment_id == payment_id
    assert items[0].agent_id == agent_id


def test_customer_cannot_debit_a_wallet_owned_by_someone_else(commission_api_env):
    client, _, wallet, _, _, agent_wallet_id, customer_id, _ = commission_api_env
    response = client.post(
        "/api/v1/payments",
        json={
            "wallet_id": str(agent_wallet_id),
            "customer_id": str(customer_id),
            "biller_code": "ElectroCo",
            "bill_reference": "METER-201",
            "amount": "350.00",
        },
        headers={"Idempotency-Key": "wallet-owner-mismatch"},
    )
    assert response.status_code == 403
    assert wallet.hold_calls == []


def test_payment_to_nonexistent_wallet_is_rejected_before_hold(commission_api_env):
    client, _, wallet, _, _, _, customer_id, _ = commission_api_env
    response = client.post(
        "/api/v1/payments",
        json={
            "wallet_id": str(uuid4()),
            "customer_id": str(customer_id),
            "biller_code": "ElectroCo",
            "bill_reference": "METER-201",
            "amount": "350.00",
        },
        headers={"Idempotency-Key": "wallet-not-found"},
    )
    assert response.status_code == 404
    assert wallet.hold_calls == []


def test_payment_rejects_whitespace_reference(commission_api_env):
    client, _, wallet, _, _, _, customer_id, customer_wallet_id = commission_api_env
    response = client.post(
        "/api/v1/payments",
        json={
            "wallet_id": str(customer_wallet_id),
            "customer_id": str(customer_id),
            "biller_code": "ElectroCo",
            "bill_reference": "   ",
            "amount": "350.00",
        },
        headers={"Idempotency-Key": "empty-reference"},
    )
    assert response.status_code == 422
    assert wallet.hold_calls == []

def test_inquiry_rejects_whitespace_reference(commission_api_env):
    client, *_ = commission_api_env
    response = client.post(
        "/api/v1/payments/inquiry",
        json={"biller_code": "ElectroCo", "bill_reference": "   ", "amount": "350.00"},
    )
    assert response.status_code == 422
