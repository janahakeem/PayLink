"""TopUpNet asynchronous REST/JSON adapter with callback support."""

from __future__ import annotations

import httpx
from decimal import Decimal

from app.biller_integration.domain.ports import InquiryResult
from app.payments.domain.ports import BillerCallResult, BillerOutcome


class TopUpNetAdapter:
    """Adapter for TopUpNet asynchronous REST/JSON API."""

    def __init__(
        self,
        base_url: str,
        callback_url: str,
        *,
        timeout_seconds: float = 10.0,
        client: httpx.Client | None = None,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._callback_url = callback_url
        self._timeout = timeout_seconds
        self._client = client

    def inquire(self, bill_reference: str) -> InquiryResult:
        return InquiryResult(
            biller_code="TOPUPNET",
            bill_reference=bill_reference,
            amount_due=None,
            is_verified=False,
            message=(
                "TopUpNet does not support live bill inquiry; "
                "amount has not been verified by the biller."
            ),
        )

    def pay(
        self, payment_ref: str, bill_reference: str, amount: Decimal
    ) -> BillerCallResult:
        url = f"{self._base_url}/api/v1/payments"
        payload = {
            "clientReference": payment_ref,
            "mobileNumber": bill_reference,
            "topupAmount": f"{amount:.2f}",
            "callbackUrl": self._callback_url,
        }
        try:
            if self._client is not None:
                response = self._client.post(url, json=payload, timeout=self._timeout)
            else:
                with httpx.Client(timeout=self._timeout) as client:
                    response = client.post(url, json=payload)
        except httpx.TimeoutException:
            return BillerCallResult(BillerOutcome.TIMEOUT, "TOPUPNET_TIMEOUT")
        except httpx.RequestError:
            return BillerCallResult(BillerOutcome.TIMEOUT, "TOPUPNET_UNREACHABLE")

        if response.status_code >= 400:
            reason = self._extract_error(response)
            if response.status_code in {408, 429} or (
                response.status_code >= 500 and not reason.startswith("TOPUPNET-1001:")
            ):
                return BillerCallResult(BillerOutcome.TIMEOUT, f"TOPUPNET-{response.status_code}")
            return BillerCallResult(BillerOutcome.REFUSED, reason)

        try:
            data = response.json()
            status_val = str(data.get("status", "")).lower()
        except (ValueError, AttributeError):
            return BillerCallResult(BillerOutcome.TIMEOUT, "TOPUPNET_BAD_RESPONSE")
        if status_val == "accepted":
            return BillerCallResult(BillerOutcome.ACCEPTED, "TOPUPNET_ACCEPTED")
        if status_val in {"confirmed", "success"}:
            return BillerCallResult(BillerOutcome.CONFIRMED)
        if status_val in {"failed", "refused", "rejected", "declined"}:
            return BillerCallResult(BillerOutcome.REFUSED, f"TOPUPNET_REFUSED: {status_val}")
        return BillerCallResult(BillerOutcome.TIMEOUT, "TOPUPNET_UNCONFIRMED")

    def query(self, payment_ref: str) -> BillerCallResult:
        url = f"{self._base_url}/api/v1/payments/{payment_ref}"
        try:
            if self._client is not None:
                response = self._client.get(url, timeout=self._timeout)
            else:
                with httpx.Client(timeout=self._timeout) as client:
                    response = client.get(url)
        except httpx.RequestError:
            return BillerCallResult(BillerOutcome.TIMEOUT, "TOPUPNET_QUERY_UNREACHABLE")

        if response.status_code in {404, 405} or response.status_code >= 500:
            return BillerCallResult(BillerOutcome.TIMEOUT, "TOPUPNET_AWAITING_CALLBACK")
        if response.status_code >= 400:
            return BillerCallResult(BillerOutcome.TIMEOUT, f"TOPUPNET_QUERY_{response.status_code}")
        try:
            status_val = str(response.json().get("status", "")).lower()
        except (ValueError, AttributeError):
            return BillerCallResult(BillerOutcome.TIMEOUT, "TOPUPNET_BAD_RESPONSE")
        if status_val in {"success", "confirmed"}:
            return BillerCallResult(BillerOutcome.CONFIRMED)
        if status_val in {"failed", "refused"}:
            return BillerCallResult(BillerOutcome.REFUSED, "TOPUPNET_FAILED")
        return BillerCallResult(BillerOutcome.TIMEOUT, "TOPUPNET_PENDING")

    @staticmethod
    def _extract_error(response: httpx.Response) -> str:
        try:
            data = response.json()
        except ValueError:
            return response.text or f"TOPUPNET-{response.status_code}"
        detail = data.get("detail") if isinstance(data, dict) else None
        if isinstance(detail, dict):
            code = detail.get("code", f"TOPUPNET-{response.status_code}")
            message = detail.get("message", "TopUpNet refused")
            return f"{code}: {message}"
        if detail:
            return str(detail)
        return f"TOPUPNET-{response.status_code}"
