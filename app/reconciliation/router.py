"""FastAPI endpoints for running and inspecting settlement reconciliation."""

from datetime import date
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import sessionmaker

from app.common.deps import get_event_publisher, get_session_factory, get_wallet_port
from app.fees.domain.payout import CommissionPayoutService
from app.fees.store import SqlFeeConfigStore
from app.messaging.domain.events import EventPublisher
from app.payments.domain.ports import WalletPort
from app.reconciliation.domain.events import ReconciliationEventPublisher
from app.reconciliation.domain.service import ReconciliationService
from app.reconciliation.store import (
    SqlPaymentReader,
    SqlReconciliationReportStore,
    SqlUnknownPaymentResolver,
)

router = APIRouter(prefix="/api/v1/reconciliation", tags=["Reconciliation"])


class ReconciliationRunRequest(BaseModel):
    biller_code: str = Field(..., min_length=1, max_length=60)
    file_date: date
    csv_text: str = Field(..., min_length=1)


@router.post("/run")
def run_reconciliation(
    body: ReconciliationRunRequest,
    async_mode: bool = True,
    session_factory: sessionmaker = Depends(get_session_factory),
    publisher: EventPublisher = Depends(get_event_publisher),
    wallet: WalletPort = Depends(get_wallet_port),
):
    if async_mode:
        event = ReconciliationEventPublisher(publisher).request_reconciliation(
            body.biller_code, body.file_date, body.csv_text
        )
        return JSONResponse(
            status_code=status.HTTP_202_ACCEPTED,
            content={
                "status": "queued",
                "event_id": event.event_id,
                "biller_code": body.biller_code,
                "file_date": body.file_date.isoformat(),
            },
        )

    calculator = SqlFeeConfigStore(session_factory).build_calculator()
    commission_payout = CommissionPayoutService(calculator, wallet)
    service = ReconciliationService(
        payments=SqlPaymentReader(session_factory),
        resolver=SqlUnknownPaymentResolver(
            session_factory, wallet, commission_payout=commission_payout
        ),
        reports=SqlReconciliationReportStore(session_factory),
    )
    report = service.run(body.biller_code, body.file_date, body.csv_text)
    return {
        "biller_code": body.biller_code,
        "file_date": body.file_date.isoformat(),
        "file_status": report.file_status.value,
        "flag_reason": report.flag_reason,
        "differences": [
            {
                "type": d.type.value,
                "reference": d.reference,
                "description": d.description,
            }
            for d in report.differences
        ],
        "resolutions": [
            {
                "reference": r.reference,
                "target_status": r.target_status,
                "reason_code": r.reason_code,
            }
            for r in report.instructions
        ],
    }


@router.get("/reports")
def list_reconciliation_reports(
    biller_code: str | None = None,
    file_date: date | None = None,
    session_factory: sessionmaker = Depends(get_session_factory),
) -> list[dict]:
    return SqlReconciliationReportStore(session_factory).list_reports(
        biller=biller_code, file_date=file_date
    )


@router.get("/reports/{report_id}")
def get_reconciliation_report(
    report_id: UUID,
    session_factory: sessionmaker = Depends(get_session_factory),
) -> dict:
    report = SqlReconciliationReportStore(session_factory).get_report_by_id(report_id)
    if report is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Reconciliation report {report_id} not found",
        )
    return report
