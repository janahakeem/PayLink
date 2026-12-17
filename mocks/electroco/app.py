import hashlib
import hmac
import json
import os
from decimal import Decimal, InvalidOperation
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

app = FastAPI(title="ElectroCo Mock", version="2.0.0")
_FAILURE_MODES = {"none", "inquiry", "payment", "all"}
_PAYMENTS: dict[str, dict[str, Any]] = {}


def _signing_secret() -> str:
    secret = os.getenv("ELECTROCO_SIGNING_SECRET", "")
    if not secret:
        raise RuntimeError("ELECTROCO_SIGNING_SECRET must be configured")
    return secret


def _failure_mode() -> str:
    mode = os.getenv("ELECTROCO_FAILURE_MODE", "none").strip().lower()
    if mode not in _FAILURE_MODES:
        raise RuntimeError(
            "ELECTROCO_FAILURE_MODE must be none, inquiry, payment, or all"
        )
    return mode


def _bill_amount_piasters() -> int:
    raw = os.getenv("ELECTROCO_BILL_AMOUNT", "275.00")
    try:
        amount = Decimal(raw)
    except InvalidOperation as exc:
        raise RuntimeError("ELECTROCO_BILL_AMOUNT must be a decimal amount") from exc
    if (
        not amount.is_finite()
        or amount <= 0
        or amount.as_tuple().exponent < -2
    ):
        raise RuntimeError(
            "ELECTROCO_BILL_AMOUNT must be positive with at most two decimals"
        )
    return int(amount * Decimal("100"))


async def _verify_signature(request: Request) -> bool:
    timestamp = request.headers.get("X-ElectroCo-Timestamp", "")
    signature = request.headers.get("X-ElectroCo-Signature", "")
    if not timestamp.isdigit() or not signature:
        return False
    body = await request.body()
    message = timestamp.encode("utf-8") + b"." + body
    expected = hmac.new(
        _signing_secret().encode("utf-8"), message, hashlib.sha256
    ).hexdigest()
    return hmac.compare_digest(signature, expected)


async def _signed_json_payload(request: Request) -> dict[str, Any] | JSONResponse:
    if not await _verify_signature(request):
        return _error(401, "Invalid request signature")
    try:
        payload = await request.json()
    except json.JSONDecodeError:
        return _error(400, "Invalid JSON request")
    if not isinstance(payload, dict):
        return _error(422, "A JSON object is required")
    return payload


def _error(status_code: int, message: str) -> JSONResponse:
    return JSONResponse(status_code=status_code, content={"message": message})


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok", "service": "electroco-mock"}


@app.post("/api/v2/inquiries")
async def inquire(request: Request) -> JSONResponse:
    payload = await _signed_json_payload(request)
    if isinstance(payload, JSONResponse):
        return payload
    if _failure_mode() in {"inquiry", "all"}:
        return _error(503, "ElectroCo inquiry is unavailable")
    if not payload.get("subscriberMeter"):
        return _error(422, "subscriberMeter is required")
    return JSONResponse(
        {
            "subscriberMeter": str(payload["subscriberMeter"]),
            "billAmountPiasters": _bill_amount_piasters(),
            "status": "FOUND",
        }
    )


@app.post("/api/v2/payments")
async def pay(request: Request) -> JSONResponse:
    payload = await _signed_json_payload(request)
    if isinstance(payload, JSONResponse):
        return payload
    if _failure_mode() in {"payment", "all"}:
        return _error(503, "ElectroCo payment is unavailable")
    transaction_ref = payload.get("transactionRef")
    subscriber_meter = payload.get("subscriberMeter")
    amount = payload.get("amountPiasters")
    if (
        not isinstance(transaction_ref, str)
        or not transaction_ref
        or not isinstance(subscriber_meter, str)
        or not subscriber_meter
        or isinstance(amount, bool)
        or not isinstance(amount, int)
        or amount <= 0
    ):
        return _error(
            422,
            "transactionRef, subscriberMeter, and positive integer amountPiasters are required",
        )
    if amount > _bill_amount_piasters():
        return _error(409, "Payment exceeds the outstanding bill")
    result = {
        "transactionRef": transaction_ref,
        "subscriberMeter": subscriber_meter,
        "amountPiasters": amount,
        "status": "CONFIRMED",
    }
    _PAYMENTS[transaction_ref] = result
    return JSONResponse(
        {"transactionRef": transaction_ref, "status": "CONFIRMED"}
    )


@app.get("/api/v2/payments/{transaction_ref}")
async def query(transaction_ref: str, request: Request) -> JSONResponse:
    if not await _verify_signature(request):
        return _error(401, "Invalid request signature")
    result = _PAYMENTS.get(transaction_ref)
    if result is None:
        return _error(404, "Payment not found")
    return JSONResponse(
        {"transactionRef": transaction_ref, "status": result["status"]}
    )
