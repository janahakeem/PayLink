from decimal import Decimal

import pytest

from app.fees.config import load_fee_config
from app.fees.domain.factory import build_strategy


def test_build_fixed_strategy_from_entry() -> None:
    strategy = build_strategy({"type": "fixed", "fee": "2.50"})
    assert strategy.calculate(Decimal("350.00")) == Decimal("2.50")


def test_build_percentage_strategy_from_entry() -> None:
    strategy = build_strategy(
        {"type": "percentage", "rate": "0.015", "minimum": "1.00"}
    )
    assert strategy.calculate(Decimal("100.00")) == Decimal("1.50")


def test_build_tiered_strategy_from_entry() -> None:
    strategy = build_strategy(
        {
            "type": "tiered",
            "threshold": "200.00",
            "fee_up_to_threshold": "2.00",
            "fee_above_threshold": "4.00",
        }
    )
    assert strategy.calculate(Decimal("200.01")) == Decimal("4.00")


def test_unknown_fee_type_is_rejected() -> None:
    with pytest.raises(ValueError):
        build_strategy({"type": "magic"})


def test_config_file_matches_the_brief() -> None:
    config = load_fee_config()

    electricity = build_strategy(config["electricity"])
    water = build_strategy(config["water"])
    mobile = build_strategy(config["mobile_topup"])
    internet = build_strategy(config["internet"])

    assert electricity.calculate(Decimal("350.00")) == Decimal("2.50")
    assert water.calculate(Decimal("350.00")) == Decimal("2.50")
    assert mobile.calculate(Decimal("100.00")) == Decimal("1.50")
    assert internet.calculate(Decimal("200.00")) == Decimal("2.00")
    assert internet.calculate(Decimal("200.01")) == Decimal("4.00")
    assert Decimal(config["agent_commission_rate"]) == Decimal("0.40")
