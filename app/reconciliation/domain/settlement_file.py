import csv
import io
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation
from enum import Enum


class SettlementFileStatus(str, Enum):
    VALID = "VALID"
    FLAGGED = "FLAGGED"


@dataclass(frozen=True)
class SettlementLine:
    reference: str
    amount: Decimal


@dataclass(frozen=True)
class SettlementFile:
    file_date: date
    status: SettlementFileStatus
    lines: tuple[SettlementLine, ...] = ()
    flag_reason: str | None = None


def _flagged(file_date: date, reason: str) -> SettlementFile:
    return SettlementFile(file_date, SettlementFileStatus.FLAGGED, (), reason)


def _parse_amount(text: str) -> Decimal | None:
    try:
        amount = Decimal(text)
    except InvalidOperation:
        return None
    return amount if amount.is_finite() else None


def parse_settlement_csv(text: str, file_date: date) -> SettlementFile:
    """Parse and validate a settlement CSV. Never raises on bad content: a bad
    file is returned as FLAGGED so support can review it (US-26 E1)."""
    rows = [row for row in csv.reader(io.StringIO(text)) if row]
    if not rows:
        return _flagged(file_date, "Empty file")

    *data_rows, trailer = rows
    if len(trailer) != 3 or trailer[0].strip() != "TOTAL":
        return _flagged(file_date, "Missing total row")

    lines: list[SettlementLine] = []
    for number, row in enumerate(data_rows, start=1):
        if len(row) != 3:
            return _flagged(file_date, f"Malformed line {number}")
        reference, amount_text, date_text = (cell.strip() for cell in row)
        amount = _parse_amount(amount_text)
        if amount is None:
            return _flagged(file_date, f"Invalid amount on line {number}")
        if date_text != file_date.isoformat():
            return _flagged(file_date, f"Wrong file date on line {number}")
        lines.append(SettlementLine(reference, amount))

    total_amount = _parse_amount(trailer[2].strip())
    if not trailer[1].strip().isdigit() or total_amount is None:
        return _flagged(file_date, "Missing total row")
    if int(trailer[1]) != len(lines):
        return _flagged(file_date, "Count mismatch with total row")
    if total_amount != sum((line.amount for line in lines), Decimal(0)):
        return _flagged(file_date, "Total amount mismatch")

    return SettlementFile(file_date, SettlementFileStatus.VALID, tuple(lines))
