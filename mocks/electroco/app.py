import os
from decimal import Decimal, InvalidOperation
from typing import Literal

from fastapi import FastAPI, HTTPException, status
from pydantic import BaseModel, Field

app = FastAPI(title="ElectroCo Mock", version="1.0.0")

_FAILURE_MODES = {"none", "inquiry", "payment", "all"}


class InquiryRequest(BaseModel):
    meter_number: str = Field(..., min_length=1, max_length=80)


class InquiryResponse(BaseModel):
    meter_number: str
    bill_amount: str
    status: Literal["found"]


class PaymentRequest(BaseModel):
    payment_reference: str = Field(..., min_length=1, max_length=120)
    meter_number: str = Field(..., min_length=1, max_length=80)
    amount: Decimal = Field(..., gt=Decimal("0"))


class PaymentResponse(BaseModel):
    payment_reference: str
    amount: str
    status: Literal["confirmed"]


def _failure_is_enabled(operation: str) -> bool:
    mode = os.getenv("ELECTROCO_FAILURE_MODE", "none").strip().lower()
    if mode not in _FAILURE_MODES:
        raise RuntimeError(
            "ELECTROCO_FAILURE_MODE must be none, inquiry, payment, or all"
        )
    return mode == operation or mode == "all"


def _bill_amount() -> Decimal:
    value = os.getenv("ELECTROCO_BILL_AMOUNT", "350.00")
    try:
        amount = Decimal(value)
    except InvalidOperation as exc:
        raise RuntimeError("ELECTROCO_BILL_AMOUNT must be a decimal amount") from exc
    if not amount.is_finite() or amount <= 0 or amount.as_tuple().exponent < -2:
        raise RuntimeError(
            "ELECTROCO_BILL_AMOUNT must be positive with at most two decimals"
        )
    return amount


def _fail_if_configured(operation: str) -> None:
    if _failure_is_enabled(operation):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"ElectroCo {operation} intentionally failed",
        )


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok", "service": "electroco-mock"}


@app.post("/api/v1/inquiries", response_model=InquiryResponse)
def inquire(body: InquiryRequest) -> InquiryResponse:
    _fail_if_configured("inquiry")
    return InquiryResponse(
        meter_number=body.meter_number,
        bill_amount=f"{_bill_amount():.2f}",
        status="found",
    )


@app.post(
    "/api/v1/payments",
    response_model=PaymentResponse,
)
def pay(body: PaymentRequest) -> PaymentResponse:
    _fail_if_configured("payment")
    return PaymentResponse(
        payment_reference=body.payment_reference,
        amount=f"{body.amount:.2f}",
        status="confirmed",
    )
