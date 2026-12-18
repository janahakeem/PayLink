"""AquaCo SOAP-style XML over HTTP adapter."""

from __future__ import annotations

from decimal import Decimal, InvalidOperation
from xml.etree import ElementTree

import httpx

from app.biller_integration.domain.ports import BillerUnavailableError, InquiryResult
from app.payments.domain.ports import BillerCallResult, BillerOutcome

SOAP_NS = "http://schemas.xmlsoap.org/soap/envelope/"


def _build_soap_envelope(operation: str, fields: dict[str, str]) -> str:
    envelope = ElementTree.Element(f"{{{SOAP_NS}}}Envelope")
    body = ElementTree.SubElement(envelope, f"{{{SOAP_NS}}}Body")
    op = ElementTree.SubElement(body, operation)
    for name, value in fields.items():
        ElementTree.SubElement(op, name).text = value
    return ElementTree.tostring(envelope, encoding="unicode", xml_declaration=True)


def _extract_fields(xml_text: str) -> dict[str, str]:
    root = ElementTree.fromstring(xml_text)
    return {
        node.tag.rsplit("}", 1)[-1]: (node.text or "").strip()
        for node in root.iter()
        if node.text and node.text.strip()
    }


def _extract_fault_reason(xml_text: str) -> tuple[str, str]:
    try:
        fields = _extract_fields(xml_text)
    except ElementTree.ParseError:
        return "AQUA-5000", "Malformed SOAP fault from AquaCo"
    code = fields.get("Code", "AQUA-5000")
    message = fields.get("Message") or fields.get("faultstring") or "AquaCo refused"
    return code, message


class AquaCoAdapter:
    """Adapter for AquaCo SOAP XML endpoint (/soap)."""

    def __init__(
        self,
        base_url: str,
        *,
        timeout_seconds: float = 10.0,
        client: httpx.Client | None = None,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._timeout = timeout_seconds
        self._client = client

    def _post_soap(self, xml_body: str) -> httpx.Response:
        headers = {"Content-Type": "text/xml"}
        if self._client is not None:
            return self._client.post(
                self._base_url, content=xml_body, headers=headers, timeout=self._timeout
            )
        with httpx.Client(timeout=self._timeout) as client:
            return client.post(self._base_url, content=xml_body, headers=headers)

    def inquire(self, bill_reference: str) -> InquiryResult:
        envelope = _build_soap_envelope(
            "GetWaterBill", {"AccountNumber": bill_reference}
        )
        try:
            response = self._post_soap(envelope)
        except httpx.RequestError as exc:
            raise BillerUnavailableError(f"AquaCo inquiry failed: {exc}") from exc

        if response.status_code >= 400:
            code, message = _extract_fault_reason(response.text)
            raise BillerUnavailableError(f"{code}: {message}")

        try:
            fields = _extract_fields(response.text)
            amount_due = Decimal(fields["BillAmount"]).quantize(Decimal("0.01"))
        except (ElementTree.ParseError, KeyError, InvalidOperation) as exc:
            raise BillerUnavailableError("Invalid SOAP response from AquaCo") from exc

        return InquiryResult(
            biller_code="AQUACO",
            bill_reference=bill_reference,
            amount_due=amount_due,
            is_verified=True,
        )

    def pay(
        self, payment_ref: str, bill_reference: str, amount: Decimal
    ) -> BillerCallResult:
        envelope = _build_soap_envelope(
            "PayWaterBill",
            {
                "InvoiceNumber": payment_ref,
                "AccountNumber": bill_reference,
                "PaymentAmount": f"{amount:.2f}",
            },
        )
        try:
            response = self._post_soap(envelope)
        except httpx.TimeoutException:
            return BillerCallResult(BillerOutcome.TIMEOUT, "AQUACO_TIMEOUT")
        except httpx.RequestError:
            return BillerCallResult(BillerOutcome.TIMEOUT, "AQUACO_UNREACHABLE")

        if response.status_code >= 400:
            code, message = _extract_fault_reason(response.text)
            if code in {"AQUA-2001", "AQUA-3001", "AQUA-4001", "AQUA-4002", "AQUA-4003"}:
                return BillerCallResult(BillerOutcome.REFUSED, f"{code}: {message}")
            return BillerCallResult(BillerOutcome.TIMEOUT, f"{code}: {message}")

        try:
            fields = _extract_fields(response.text)
        except ElementTree.ParseError:
            return BillerCallResult(BillerOutcome.TIMEOUT, "AQUACO_BAD_XML")

        payment_status = fields.get("PaymentStatus", "").upper()
        if payment_status == "CONFIRMED":
            return BillerCallResult(BillerOutcome.CONFIRMED)
        if payment_status in {"FAILED", "REFUSED", "REJECTED", "DECLINED"}:
            return BillerCallResult(BillerOutcome.REFUSED, "AQUA-5001: Payment not confirmed")
        return BillerCallResult(BillerOutcome.TIMEOUT, "AQUACO_UNCONFIRMED")

    def query(self, payment_ref: str) -> BillerCallResult:
        envelope = _build_soap_envelope(
            "GetWaterPaymentStatus", {"InvoiceNumber": payment_ref}
        )
        try:
            response = self._post_soap(envelope)
        except httpx.RequestError:
            return BillerCallResult(BillerOutcome.TIMEOUT, "AQUACO_QUERY_UNREACHABLE")

        if response.status_code >= 400:
            code, message = _extract_fault_reason(response.text)
            if code == "AQUA-4004":
                return BillerCallResult(BillerOutcome.TIMEOUT, "AQUACO_QUERY_UNSUPPORTED")
            return BillerCallResult(BillerOutcome.TIMEOUT, f"{code}: {message}")

        try:
            fields = _extract_fields(response.text)
        except ElementTree.ParseError:
            return BillerCallResult(BillerOutcome.TIMEOUT, "AQUACO_BAD_XML")
        status_val = fields.get("PaymentStatus", "").upper()
        if status_val == "CONFIRMED":
            return BillerCallResult(BillerOutcome.CONFIRMED)
        if status_val in {"FAILED", "REFUSED"}:
            return BillerCallResult(BillerOutcome.REFUSED, "AQUACO_FAILED")
        return BillerCallResult(BillerOutcome.TIMEOUT, "AQUACO_PENDING")
