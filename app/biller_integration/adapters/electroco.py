"""ElectroCo REST/JSON adapter (supports v1 pounds and v2 piasters + HMAC signature)."""

from __future__ import annotations

import hashlib
import hmac
import json
import time
from collections.abc import Callable
from decimal import Decimal, InvalidOperation
from typing import Any

import httpx

from app.biller_integration.domain.ports import BillerUnavailableError, InquiryResult
from app.payments.domain.ports import BillerCallResult, BillerOutcome

PIASTERS_PER_EGP = Decimal("100")


def to_piasters(amount: Decimal) -> int:
    return int((amount * PIASTERS_PER_EGP).to_integral_value())


def from_piasters(piasters: int) -> Decimal:
    return (Decimal(piasters) / PIASTERS_PER_EGP).quantize(Decimal("0.01"))


class ElectroCoAdapter:
    """Adapter for ElectroCo REST/JSON API (v1 and Phase 2 v2 signed piaster API)."""

    def __init__(
        self,
        base_url: str,
        *,
        api_version: str = "v2",
        signing_secret: str | None = None,
        timeout_seconds: float = 10.0,
        client: httpx.Client | None = None,
        timestamp_fn: Callable[[], int] | None = None,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._api_version = api_version.lower()
        if self._api_version not in {"v1", "v2"}:
            raise ValueError(f"Unsupported ElectroCo API version: {api_version}")
        if self._api_version == "v2" and not signing_secret:
            raise ValueError("A signing secret is required for ElectroCo API v2")
        self._signing_secret = signing_secret or ""
        self._timeout = timeout_seconds
        self._client = client
        self._timestamp_fn = timestamp_fn or (lambda: int(time.time()))

    def _sign_headers(self, body_bytes: bytes) -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if self._api_version == "v2":
            ts = str(self._timestamp_fn())
            message = f"{ts}.".encode("utf-8") + body_bytes
            sig = hmac.new(
                self._signing_secret.encode("utf-8"), message, hashlib.sha256
            ).hexdigest()
            headers["X-ElectroCo-Timestamp"] = ts
            headers["X-ElectroCo-Signature"] = sig
        return headers

    def _post_json(self, path: str, payload: dict[str, Any]) -> httpx.Response:
        body_bytes = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode(
            "utf-8"
        )
        headers = self._sign_headers(body_bytes)
        url = f"{self._base_url}{path}"
        if self._client is not None:
            return self._client.post(
                url, content=body_bytes, headers=headers, timeout=self._timeout
            )
        with httpx.Client(timeout=self._timeout) as client:
            return client.post(url, content=body_bytes, headers=headers)

    def _get(self, path: str) -> httpx.Response:
        headers = self._sign_headers(b"")
        url = f"{self._base_url}{path}"
        if self._client is not None:
            return self._client.get(url, headers=headers, timeout=self._timeout)
        with httpx.Client(timeout=self._timeout) as client:
            return client.get(url, headers=headers)

    def inquire(self, bill_reference: str) -> InquiryResult:
        if self._api_version == "v2":
            path = "/api/v2/inquiries"
            payload = {"subscriberMeter": bill_reference}
        else:
            path = "/api/v1/inquiries"
            payload = {"meter_number": bill_reference}

        try:
            response = self._post_json(path, payload)
        except httpx.RequestError as exc:
            raise BillerUnavailableError(f"ElectroCo inquiry failed: {exc}") from exc

        if response.status_code >= 400:
            raise BillerUnavailableError(
                f"ElectroCo inquiry refused ({response.status_code}): {response.text}"
            )
        try:
            data = response.json()
            if self._api_version == "v2":
                raw_piasters = data["billAmountPiasters"]
                if type(raw_piasters) is not int or raw_piasters < 0:
                    raise ValueError("Expected nonnegative integer piasters")
                amount_due = from_piasters(raw_piasters)
            else:
                amount_due = Decimal(str(data["bill_amount"]))
                if not amount_due.is_finite() or amount_due < 0:
                    raise ValueError("Invalid bill amount")
                amount_due = amount_due.quantize(Decimal("0.01"))
        except (ValueError, TypeError, KeyError, InvalidOperation) as exc:
            raise BillerUnavailableError("Invalid ElectroCo inquiry response") from exc
        return InquiryResult(
            biller_code="ELECTROCO",
            bill_reference=bill_reference,
            amount_due=amount_due,
            is_verified=True,
        )

    def pay(
        self, payment_ref: str, bill_reference: str, amount: Decimal
    ) -> BillerCallResult:
        if self._api_version == "v2":
            path = "/api/v2/payments"
            payload: dict[str, Any] = {
                "transactionRef": payment_ref,
                "subscriberMeter": bill_reference,
                "amountPiasters": to_piasters(amount),
            }
        else:
            path = "/api/v1/payments"
            payload = {
                "payment_reference": payment_ref,
                "meter_number": bill_reference,
                "amount": f"{amount:.2f}",
            }

        try:
            response = self._post_json(path, payload)
        except httpx.TimeoutException:
            return BillerCallResult(BillerOutcome.TIMEOUT, "ELECTROCO_TIMEOUT")
        except httpx.RequestError:
            return BillerCallResult(BillerOutcome.TIMEOUT, "ELECTROCO_UNREACHABLE")

        if response.status_code >= 400:
            reason = self._extract_error(response)
            # The documented mock refusal is explicit; intermediary failures are ambiguous.
            if response.status_code in {408, 429} or (
                response.status_code >= 500 and reason != "ElectroCo payment is unavailable"
            ):
                return BillerCallResult(BillerOutcome.TIMEOUT, f"ELECTROCO-{response.status_code}")
            return BillerCallResult(
                BillerOutcome.REFUSED,
                f"ELECTROCO-{response.status_code}: {reason}",
            )

        try:
            data = response.json()
            status_val = str(data.get("status", "")).lower()
        except (ValueError, AttributeError):
            return BillerCallResult(BillerOutcome.TIMEOUT, "ELECTROCO_BAD_RESPONSE")
        if status_val in {"confirmed", "paid", "success"}:
            return BillerCallResult(BillerOutcome.CONFIRMED)
        if status_val in {"failed", "refused", "rejected", "declined"}:
            return BillerCallResult(
                BillerOutcome.REFUSED,
                f"ELECTROCO_REFUSED: {data.get('message', status_val)}",
            )
        return BillerCallResult(BillerOutcome.TIMEOUT, "ELECTROCO_UNCONFIRMED")

    def query(self, payment_ref: str) -> BillerCallResult:
        path = (
            f"/api/v2/payments/{payment_ref}"
            if self._api_version == "v2"
            else f"/api/v1/payments/{payment_ref}"
        )
        try:
            response = self._get(path)
        except httpx.RequestError:
            return BillerCallResult(BillerOutcome.TIMEOUT, "ELECTROCO_QUERY_UNREACHABLE")

        if response.status_code == 404 and self._extract_error(response) == "Payment not found":
            return BillerCallResult(BillerOutcome.REFUSED, "ELECTROCO_NOT_FOUND")
        if response.status_code >= 500:
            return BillerCallResult(BillerOutcome.TIMEOUT, "ELECTROCO_QUERY_5XX")
        if response.status_code >= 400:
            return BillerCallResult(
                BillerOutcome.TIMEOUT,
                f"ELECTROCO_QUERY_{response.status_code}",
            )
        try:
            status_val = str(response.json().get("status", "")).lower()
        except (ValueError, AttributeError):
            return BillerCallResult(BillerOutcome.TIMEOUT, "ELECTROCO_BAD_RESPONSE")
        if status_val in {"confirmed", "paid", "success"}:
            return BillerCallResult(BillerOutcome.CONFIRMED)
        if status_val in {"failed", "refused"}:
            return BillerCallResult(BillerOutcome.REFUSED, "ELECTROCO_FAILED")
        return BillerCallResult(BillerOutcome.TIMEOUT, "ELECTROCO_PENDING")

    @staticmethod
    def _extract_error(response: httpx.Response) -> str:
        try:
            data = response.json()
        except ValueError:
            return response.text or "refused"
        if isinstance(data, dict):
            detail = data.get("detail")
            if isinstance(detail, dict):
                return f"{detail.get('code', '')} {detail.get('message', '')}".strip()
            if detail:
                return str(detail)
            return str(data.get("message") or data)
        return str(data)
