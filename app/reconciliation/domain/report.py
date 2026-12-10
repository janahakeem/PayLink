from dataclasses import dataclass
from enum import Enum

from app.reconciliation.domain.settlement_file import SettlementFileStatus


class DifferenceType(str, Enum):
    MISMATCH = "MISMATCH"
    UNMATCHED_BILLER_RECORD = "UNMATCHED_BILLER_RECORD"
    MISSING_FROM_SETTLEMENT = "MISSING_FROM_SETTLEMENT"


@dataclass(frozen=True)
class ReconciliationDifference:
    type: DifferenceType
    reference: str
    description: str


@dataclass(frozen=True)
class ReconciliationReport:
    file_status: SettlementFileStatus
    flag_reason: str | None = None
    differences: tuple[ReconciliationDifference, ...] = ()