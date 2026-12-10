from datetime import date
from decimal import Decimal

import pytest

from app.reconciliation.domain.settlement_file import (
    SettlementFileStatus,
    parse_settlement_csv,
)

FILE_DATE = date(2026, 12, 10)

VALID_CSV = "PL-1001,350.00,2026-12-10\nPL-1002,120.50,2026-12-10\nTOTAL,2,470.50\n"


def test_valid_file_is_parsed_into_lines():
    settlement = parse_settlement_csv(VALID_CSV, FILE_DATE)
    assert settlement.status == SettlementFileStatus.VALID
    assert settlement.file_date == FILE_DATE
    assert settlement.flag_reason is None
    assert [(line.reference, line.amount) for line in settlement.lines] == [
        ("PL-1001", Decimal("350.00")),
        ("PL-1002", Decimal("120.50")),
    ]


def test_blank_lines_are_ignored():
    settlement = parse_settlement_csv("\n" + VALID_CSV + "\n", FILE_DATE)
    assert settlement.status == SettlementFileStatus.VALID
    assert len(settlement.lines) == 2


@pytest.mark.parametrize(
    "csv_text, expected_reason",
    [
        ("", "empty"),
        ("PL-1001,350.00,2026-12-10\n", "total row"),
        ("PL-1001,350.00,2026-12-10\nTOTAL,x,350.00\n", "total row"),
        ("PL-1001,350.00,2026-12-10\nTOTAL,2,350.00\n", "count"),
        ("PL-1001,350.00,2026-12-10\nTOTAL,1,999.00\n", "total amount"),
        ("PL-1001,350.00,2026-12-09\nTOTAL,1,350.00\n", "date"),
        ("PL-1001,abc,2026-12-10\nTOTAL,1,350.00\n", "invalid amount"),
        ("PL-1001,NaN,2026-12-10\nTOTAL,1,350.00\n", "invalid amount"),
        ("PL-1001,350.00\nTOTAL,1,350.00\n", "malformed"),
    ],
)
def test_bad_file_is_flagged_with_reason_and_no_lines(csv_text, expected_reason):
    settlement = parse_settlement_csv(csv_text, FILE_DATE)
    assert settlement.status == SettlementFileStatus.FLAGGED
    assert expected_reason in settlement.flag_reason.lower()
    assert settlement.lines == ()
