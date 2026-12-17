import asyncio
import os
from decimal import Decimal, InvalidOperation
from typing import Literal
from uuid import uuid4

import httpx
from fastapi import BackgroundTasks, FastAPI, HTTPException, status
from pydantic import BaseModel, Field, HttpUrl, field_validator

app = FastAPI(title="TopUpNet Mock", version="1.0.0")
_FAILURE_MODES = {"none", "accept", "callback", "all"}


class PaymentRequest(BaseModel):
    clientReference: str = Field(min_length=1, max_length=120)
    mobileNumber: str = Field(min_length=1, max_length=40)
    topupAmount: Decimal = Field(gt=Decimal("0"))
    callbackUrl: HttpUrl

    @field_validator("topupAmount", mode="before")
    @classmethod
    def require_exact_decimal(cls, value: str | Decimal) -> Decimal:
        if not isinstance(value, (str, Decimal)):
            raise ValueError("topupAmount must be a decimal string")
        try:
            amount = Decimal(value)
        except InvalidOperation as exc:
            raise ValueError("topupAmount must be a decimal string") from exc
        if not amount.is_finite() or amount.as_tuple().exponent < -2:
            raise ValueError("topupAmount must be finite with at most two decimals")
        return amount


def _failure_mode() -> str:
    mode = os.getenv("TOPUPNET_FAILURE_MODE", "none").strip().lower()
    if mode not in _FAILURE_MODES:
        raise RuntimeError("TOPUPNET_FAILURE_MODE must be none, accept, callback, or all")
    return mode


def _callback_result() -> Literal["success", "failed"]:
    mode = _failure_mode()
    result = "failed" if mode == "callback" else os.getenv(
        "TOPUPNET_CALLBACK_RESULT", "success"
    ).strip().lower()
    if result not in {"success", "failed"}:
        raise RuntimeError("TOPUPNET_CALLBACK_RESULT must be success or failed")
    return result


def _callback_delay() -> float:
    raw = os.getenv("TOPUPNET_CALLBACK_DELAY_SECONDS", "0.25")
    try:
        delay = float(raw)
    except ValueError as exc:
        raise RuntimeError("TOPUPNET_CALLBACK_DELAY_SECONDS must be positive") from exc
    if not 0 < delay <= 60:
        raise RuntimeError("TOPUPNET_CALLBACK_DELAY_SECONDS must be positive and at most 60")
    return delay


def _duplicate_callback_enabled() -> bool:
    value = os.getenv("TOPUPNET_DUPLICATE_CALLBACK", "false").strip().lower()
    if value not in {"true", "false"}:
        raise RuntimeError("TOPUPNET_DUPLICATE_CALLBACK must be true or false")
    return value == "true"


def _callback_secret() -> str | None:
    return os.getenv("TOPUPNET_CALLBACK_SECRET") or os.getenv("BILLER_CALLBACK_SECRET")


def _trusted_callback_url() -> str:
    return str(HttpUrl(os.getenv(
        "TOPUPNET_TRUSTED_CALLBACK_URL",
        "http://localhost:8000/api/v1/payments/callbacks/TOPUPNET",
    )))


async def _post_callback(callback_url: str, payload: dict[str, str]) -> None:
    secret = _callback_secret()
    headers = {}
    if secret:
        # Never send the shared credential to an arbitrary request-supplied URL.
        if callback_url != _trusted_callback_url():
            raise RuntimeError("TopUpNet callback destination is not trusted")
        headers["X-Callback-Secret"] = secret
    async with httpx.AsyncClient(timeout=10) as client:
        response = await client.post(callback_url, json=payload, headers=headers)
        response.raise_for_status()


async def _send_callback(
    callback_url: str,
    payload: dict[str, str],
    duplicate: bool,
    delay: float,
) -> None:
    await asyncio.sleep(delay)
    for _ in range(2 if duplicate else 1):
        await _post_callback(callback_url, payload)


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok", "service": "topupnet-mock"}


@app.post("/api/v1/payments", status_code=status.HTTP_202_ACCEPTED)
def pay(
    body: PaymentRequest,
    background_tasks: BackgroundTasks,
) -> dict[str, str]:
    mode = _failure_mode()
    if mode in {"accept", "all"}:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail={
                "code": "TOPUPNET-1001",
                "message": "TopUpNet could not accept the request",
            },
        )

    if _callback_secret() and str(body.callbackUrl) != _trusted_callback_url():
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="TopUpNet callback destination is not trusted",
        )

    callback = {
        "clientReference": body.clientReference,
        "eventId": str(uuid4()),
        "status": _callback_result(),
    }
    background_tasks.add_task(
        _send_callback,
        str(body.callbackUrl),
        callback,
        _duplicate_callback_enabled(),
        _callback_delay(),
    )
    return {"clientReference": body.clientReference, "status": "accepted"}
