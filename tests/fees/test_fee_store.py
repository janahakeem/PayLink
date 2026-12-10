from datetime import date, datetime
from decimal import Decimal
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.fees.models import FeePromotion, FeeRule
from app.fees.store import SqlFeeConfigStore

CAIRO = ZoneInfo("Africa/Cairo")


@pytest.fixture
def fee_store():
    engine = create_engine("sqlite:///:memory:")
    FeeRule.__table__.create(engine)
    FeePromotion.__table__.create(engine)
    session_factory = sessionmaker(bind=engine)
    store = SqlFeeConfigStore(session_factory)
    store.upsert_rule(
        biller_code="ElectroCo",
        rule_name="electricity",
        fee_type="fixed",
        fee_value=Decimal("2.50"),
    )
    store.upsert_rule(
        biller_code="TopUpNet",
        rule_name="mobile_topup",
        fee_type="percentage",
        fee_value=Decimal("0.015"),
        minimum_fee=Decimal("1.00"),
    )
    store.upsert_rule(
        biller_code="NetCo",
        rule_name="internet",
        fee_type="tiered",
        fee_value=Decimal("2.00"),
        tier_threshold=Decimal("200.00"),
        fee_above_threshold=Decimal("4.00"),
    )
    yield store
    engine.dispose()


def test_builds_fee_calculator_from_database_rules(fee_store):
    calc = fee_store.build_calculator()
    paid_at = datetime(2026, 12, 10, 12, 0, tzinfo=CAIRO)

    assert calc.calculate_fee("ElectroCo", Decimal("350.00"), paid_at) == Decimal(
        "2.50"
    )
    assert calc.calculate_fee("TopUpNet", Decimal("100.00"), paid_at) == Decimal("1.50")
    assert calc.calculate_fee("NetCo", Decimal("250.00"), paid_at) == Decimal("4.00")
    assert calc.calculate_commission(Decimal("2.50")) == Decimal("1.00")


def test_updating_rule_changes_fee_without_redeploying(fee_store):
    paid_at = datetime(2026, 12, 10, 12, 0, tzinfo=CAIRO)
    fee_store.upsert_rule(
        biller_code="ElectroCo",
        rule_name="electricity",
        fee_type="fixed",
        fee_value=Decimal("3.75"),
    )

    calc = fee_store.build_calculator()
    assert calc.calculate_fee("ElectroCo", Decimal("350.00"), paid_at) == Decimal(
        "3.75"
    )


def test_setting_and_clearing_promotion_updates_calculator(fee_store):
    paid_at = datetime(2026, 12, 15, 12, 0, tzinfo=CAIRO)
    fee_store.set_promotion("ElectroCo", date(2026, 12, 10), date(2026, 12, 20))

    assert fee_store.build_calculator().calculate_fee(
        "ElectroCo", Decimal("350.00"), paid_at
    ) == Decimal("0.00")
    assert fee_store.build_calculator().calculate_fee(
        "TopUpNet", Decimal("100.00"), paid_at
    ) == Decimal("1.50")

    fee_store.clear_promotion()
    assert fee_store.build_calculator().calculate_fee(
        "ElectroCo", Decimal("350.00"), paid_at
    ) == Decimal("2.50")


def test_setting_new_promotion_replaces_previous_active_promotion(fee_store):
    paid_at = datetime(2026, 12, 15, 12, 0, tzinfo=CAIRO)
    fee_store.set_promotion("ElectroCo", date(2026, 12, 10), date(2026, 12, 20))
    fee_store.set_promotion("TopUpNet", date(2026, 12, 10), date(2026, 12, 20))

    calc = fee_store.build_calculator()
    assert calc.calculate_fee("ElectroCo", Decimal("350.00"), paid_at) == Decimal(
        "2.50"
    )
    assert calc.calculate_fee("TopUpNet", Decimal("100.00"), paid_at) == Decimal("0.00")


def test_invalid_fee_rule_is_rejected_before_saving(fee_store):
    with pytest.raises(ValueError):
        fee_store.upsert_rule(
            biller_code="ElectroCo",
            rule_name="electricity",
            fee_type="percentage",
            fee_value=Decimal("0.015"),
            minimum_fee=None,
        )
