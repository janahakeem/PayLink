from datetime import date, datetime, timezone
from decimal import Decimal
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.orm import sessionmaker

from app.accounts_wallet.models import AuditLog, User, Wallet
from app.billers.models import Biller, BillerService
from app.common.domain.clock import CAIRO_TZ
from app.payments.models import Payment
from app.reconciliation.domain.report import (
    DifferenceType,
    ReconciliationDifference,
    ReconciliationReport,
    ResolutionInstruction,
)
from app.reconciliation.domain.service import ReconciliationService
from app.reconciliation.domain.settlement_file import SettlementFileStatus
from app.reconciliation.models import (
    ReconciliationDifferenceModel,
    ReconciliationReportModel,
    ReconciliationResolutionModel,
)
from app.reconciliation.store import (
    SqlPaymentReader,
    SqlReconciliationReportStore,
    SqlUnknownPaymentResolver,
)
from tests.payments.fakes import FakeWallet


@compiles(PG_UUID, "sqlite")
def _compile_pg_uuid_sqlite(type_, compiler, **kw):
    return "CHAR(36)"


@compiles(JSONB, "sqlite")
def _compile_jsonb_sqlite(type_, compiler, **kw):
    return "TEXT"


@pytest.fixture
def db_session_factory():
    engine = create_engine("sqlite:///:memory:")
    for table in (
        User.__table__,
        Wallet.__table__,
        Biller.__table__,
        BillerService.__table__,
        AuditLog.__table__,
        Payment.__table__,
        ReconciliationReportModel.__table__,
        ReconciliationDifferenceModel.__table__,
        ReconciliationResolutionModel.__table__,
    ):
        table.create(engine)
    factory = sessionmaker(bind=engine)
    yield factory
    engine.dispose()


def _seed_payment(
    session_factory,
    *,
    wallet_id,
    amount: Decimal,
    fee: Decimal,
    status: str,
    created_at: datetime,
    unknown_since: datetime | None = None,
    service_id=None,
) -> tuple[object, str]:
    payment_id = uuid4()
    with session_factory() as session:
        session.add(
            Payment(
                payment_id=payment_id,
                wallet_id=wallet_id,
                service_id=service_id,
                idempotency_key=str(uuid4()),
                bill_reference="METER-1",
                amount=amount,
                service_fee=fee,
                total_amount=amount + fee,
                status=status,
                unknown_since=unknown_since,
                created_at=created_at.astimezone(timezone.utc),
                updated_at=created_at.astimezone(timezone.utc),
            )
        )
        session.commit()
    return payment_id, f"PAY-{payment_id}"


def test_report_store_persists_and_reconstructs_full_report(db_session_factory):
    store = SqlReconciliationReportStore(db_session_factory)
    file_date = date(2026, 12, 10)
    report = ReconciliationReport(
        file_status=SettlementFileStatus.VALID,
        flag_reason=None,
        differences=(
            ReconciliationDifference(
                DifferenceType.MISMATCH, "PAY-1", "PayLink has FAILED"
            ),
        ),
        instructions=(
            ResolutionInstruction("PAY-2", "COMPLETED", "SETTLEMENT_CONFIRMED"),
        ),
    )

    store.save("ElectroCo", file_date, "abc123", report)
    loaded = store.get_by_file_hash("ElectroCo", file_date, "abc123")

    assert loaded == report
    assert store.get_by_file_hash("ElectroCo", file_date, "other") is None


def test_payment_reader_filters_by_cairo_day(db_session_factory):
    electro_service_id = _seed_biller_service(
        db_session_factory,
        code="ELECTROCO",
        name="ElectroCo",
        service_code="ELECTRICITY",
    )
    wallet_id = uuid4()
    # 2026-12-10 00:30 Cairo (2026-12-09 22:30 UTC) belongs to 2026-12-10
    _, ref_in_day = _seed_payment(
        db_session_factory,
        wallet_id=wallet_id,
        service_id=electro_service_id,
        amount=Decimal("350.00"),
        fee=Decimal("2.50"),
        status="COMPLETED",
        created_at=datetime(2026, 12, 10, 0, 30, tzinfo=CAIRO_TZ),
    )
    # 2026-12-09 23:30 Cairo belongs to the previous day
    _seed_payment(
        db_session_factory,
        wallet_id=wallet_id,
        service_id=electro_service_id,
        amount=Decimal("100.00"),
        fee=Decimal("2.50"),
        status="COMPLETED",
        created_at=datetime(2026, 12, 9, 23, 30, tzinfo=CAIRO_TZ),
    )

    reader = SqlPaymentReader(db_session_factory)
    snapshots = reader.list_for_reconciliation("ElectroCo", date(2026, 12, 10))

    assert [(s.reference, s.amount, s.status) for s in snapshots] == [
        (ref_in_day, Decimal("350.00"), "COMPLETED")
    ]


def test_end_to_end_reconciliation_with_sql_stores_and_fake_wallet(db_session_factory):
    electro_service_id = _seed_biller_service(
        db_session_factory,
        code="ELECTROCO",
        name="ElectroCo",
        service_code="ELECTRICITY",
    )
    wallet_id = uuid4()
    wallet = FakeWallet(Decimal("1000.00"))
    created = datetime(2026, 12, 10, 12, 0, tzinfo=CAIRO_TZ)

    p_confirm_id, p_confirm_ref = _seed_payment(
        db_session_factory,
        wallet_id=wallet_id,
        service_id=electro_service_id,
        amount=Decimal("350.00"),
        fee=Decimal("2.50"),
        status="UNKNOWN",
        created_at=created,
        unknown_since=created,
    )
    p_fail_id, p_fail_ref = _seed_payment(
        db_session_factory,
        wallet_id=wallet_id,
        service_id=electro_service_id,
        amount=Decimal("120.00"),
        fee=Decimal("2.50"),
        status="UNKNOWN",
        created_at=created,
        unknown_since=created,
    )
    p_failed_id, p_failed_ref = _seed_payment(
        db_session_factory,
        wallet_id=wallet_id,
        service_id=electro_service_id,
        amount=Decimal("200.00"),
        fee=Decimal("2.50"),
        status="FAILED",
        created_at=created,
    )
    wallet.hold(wallet_id, Decimal("352.50"), p_confirm_ref)
    wallet.hold(wallet_id, Decimal("122.50"), p_fail_ref)

    csv_text = (
        f"{p_confirm_ref},350.00,2026-12-10\n"
        f"{p_failed_ref},200.00,2026-12-10\n"
        "TOTAL,2,550.00\n"
    )
    service = ReconciliationService(
        payments=SqlPaymentReader(db_session_factory),
        resolver=SqlUnknownPaymentResolver(db_session_factory, wallet),
        reports=SqlReconciliationReportStore(db_session_factory),
    )

    first = service.run("ElectroCo", date(2026, 12, 10), csv_text)
    second = service.run("ElectroCo", date(2026, 12, 10), csv_text)

    assert second == first
    assert len(first.differences) == 1
    assert first.differences[0].reference == p_failed_ref
    assert p_confirm_ref in wallet.captured
    assert p_fail_ref in wallet.released

    with db_session_factory() as session:
        assert session.get(Payment, p_confirm_id).status == "COMPLETED"
        assert session.get(Payment, p_confirm_id).unknown_since is None
        assert session.get(Payment, p_fail_id).status == "REFUNDED"
        assert session.get(Payment, p_failed_id).status == "FAILED"
        audits = session.execute(select(AuditLog)).scalars().all()
        assert len(audits) == 2
        assert {a.reason for a in audits} == {
            "SETTLEMENT_CONFIRMED",
            "SETTLEMENT_NOT_FOUND",
        }


def _seed_biller_service(session_factory, *, code: str, name: str, service_code: str):
    biller_id = uuid4()
    service_id = uuid4()
    with session_factory() as session:
        session.add(
            Biller(
                biller_id=biller_id,
                code=code,
                name=name,
                protocol="REST_JSON",
                adapter_key=code.lower(),
                is_active=True,
            )
        )
        session.add(
            BillerService(
                service_id=service_id,
                biller_id=biller_id,
                code=service_code,
                name=service_code.title(),
                min_amount=Decimal("5.00"),
                max_amount=Decimal("10000.00"),
                is_active=True,
            )
        )
        session.commit()
    return service_id


def test_reconciliation_ignores_other_billers_payments(db_session_factory):
    electro_service_id = _seed_biller_service(
        db_session_factory,
        code="ELECTROCO",
        name="ElectroCo",
        service_code="ELECTRICITY",
    )
    aqua_service_id = _seed_biller_service(
        db_session_factory,
        code="AQUACO",
        name="AquaCo",
        service_code="WATER",
    )

    wallet_id = uuid4()
    wallet = FakeWallet(Decimal("1000.00"))
    created = datetime(2026, 12, 10, 12, 0, tzinfo=CAIRO_TZ)

    _, electro_ref = _seed_payment(
        db_session_factory,
        wallet_id=wallet_id,
        service_id=electro_service_id,
        amount=Decimal("350.00"),
        fee=Decimal("2.50"),
        status="COMPLETED",
        created_at=created,
    )
    aqua_completed_id, _ = _seed_payment(
        db_session_factory,
        wallet_id=wallet_id,
        service_id=aqua_service_id,
        amount=Decimal("200.00"),
        fee=Decimal("2.50"),
        status="COMPLETED",
        created_at=created,
    )
    aqua_unknown_id, aqua_unknown_ref = _seed_payment(
        db_session_factory,
        wallet_id=wallet_id,
        service_id=aqua_service_id,
        amount=Decimal("150.00"),
        fee=Decimal("2.50"),
        status="UNKNOWN",
        created_at=created,
        unknown_since=created,
    )
    wallet.hold(wallet_id, Decimal("152.50"), aqua_unknown_ref)

    csv_text = f"{electro_ref},350.00,2026-12-10\nTOTAL,1,350.00\n"
    service = ReconciliationService(
        payments=SqlPaymentReader(db_session_factory),
        resolver=SqlUnknownPaymentResolver(db_session_factory, wallet),
        reports=SqlReconciliationReportStore(db_session_factory),
    )

    report = service.run("ElectroCo", date(2026, 12, 10), csv_text)

    assert report.file_status == SettlementFileStatus.VALID
    assert report.differences == ()
    assert report.instructions == ()
    assert aqua_unknown_ref not in wallet.released
    assert wallet.held[aqua_unknown_ref] == Decimal("152.50")

    with db_session_factory() as session:
        assert session.get(Payment, aqua_completed_id).status == "COMPLETED"
        assert session.get(Payment, aqua_unknown_id).status == "UNKNOWN"
        assert session.execute(select(AuditLog)).scalars().all() == []
