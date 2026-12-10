from decimal import ROUND_HALF_UP, Decimal

CENT = Decimal("0.01")


def round_money(value: Decimal) -> Decimal:
    """Round to 2 decimals, with exact halves going up."""
    return value.quantize(CENT, rounding=ROUND_HALF_UP)
