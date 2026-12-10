from decimal import Decimal
from typing import Any

from app.fees.domain.strategies import (
    FixedFeeStrategy,
    PercentageFeeStrategy,
    TieredFeeStrategy,
)


def build_strategy(entry: dict[str, Any]):
    fee_type = entry["type"]

    if fee_type == "fixed":
        return FixedFeeStrategy(fee=Decimal(entry["fee"]))
    if fee_type == "percentage":
        return PercentageFeeStrategy(
            rate=Decimal(entry["rate"]),
            minimum=Decimal(entry["minimum"]),
        )
    if fee_type == "tiered":
        return TieredFeeStrategy(
            threshold=Decimal(entry["threshold"]),
            fee_up_to_threshold=Decimal(entry["fee_up_to_threshold"]),
            fee_above_threshold=Decimal(entry["fee_above_threshold"]),
        )

    raise ValueError(f"Unknown fee type: {fee_type}")
