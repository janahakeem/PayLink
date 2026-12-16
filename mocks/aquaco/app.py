import asyncio
import os
from decimal import Decimal, InvalidOperation
from xml.etree import ElementTree

from fastapi import FastAPI, Request, Response

SOAP_NS = "http://schemas.xmlsoap.org/soap/envelope/"
FAILURE_MODES = {"none", "inquiry", "payment", "all"}

ElementTree.register_namespace("soap", SOAP_NS)

app = FastAPI(title="AquaCo Mock", version="1.0.0")


def _local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _amount(raw: str, *, setting: str) -> Decimal:
    try:
        amount = Decimal(raw)
    except InvalidOperation as exc:
        raise ValueError(f"{setting} must be a decimal amount") from exc
    if not amount.is_finite() or amount <= 0 or amount.as_tuple().exponent < -2:
        raise ValueError(f"{setting} must be positive with at most two decimals")
    return amount


def _bill_amount() -> Decimal:
    return _amount(os.getenv("AQUACO_BILL_AMOUNT", "275.00"), setting="AQUACO_BILL_AMOUNT")


def _delay_seconds() -> float:
    raw = os.getenv("AQUACO_DELAY_SECONDS", "3")
    try:
        delay = float(raw)
    except ValueError as exc:
        raise RuntimeError("AQUACO_DELAY_SECONDS must be between 2 and 4") from exc
    if not 2 <= delay <= 4:
        raise RuntimeError("AQUACO_DELAY_SECONDS must be between 2 and 4")
    return delay


def _failure_is_enabled(operation: str) -> bool:
    mode = os.getenv("AQUACO_FAILURE_MODE", "none").strip().lower()
    if mode not in FAILURE_MODES:
        raise RuntimeError("AQUACO_FAILURE_MODE must be none, inquiry, payment, or all")
    return mode == operation or mode == "all"


def _soap_document(payload: ElementTree.Element) -> str:
    envelope = ElementTree.Element(f"{{{SOAP_NS}}}Envelope")
    body = ElementTree.SubElement(envelope, f"{{{SOAP_NS}}}Body")
    body.append(payload)
    return ElementTree.tostring(envelope, encoding="unicode", xml_declaration=True)


def _fault(code: str, message: str) -> Response:
    fault = ElementTree.Element(f"{{{SOAP_NS}}}Fault")
    ElementTree.SubElement(fault, "faultcode").text = "soap:Server"
    ElementTree.SubElement(fault, "faultstring").text = message
    detail = ElementTree.SubElement(fault, "detail")
    error = ElementTree.SubElement(detail, "AquaCoError")
    ElementTree.SubElement(error, "Code").text = code
    ElementTree.SubElement(error, "Message").text = message
    return Response(
        content=_soap_document(fault),
        status_code=500,
        media_type="text/xml",
    )


def _success(operation: str, fields: dict[str, str]) -> Response:
    payload = ElementTree.Element(f"{operation}Response")
    for name, value in fields.items():
        ElementTree.SubElement(payload, name).text = value
    return Response(
        content=_soap_document(payload),
        media_type="text/xml",
    )


def _parse_soap_request(document: bytes) -> tuple[str, dict[str, str]]:
    root = ElementTree.fromstring(document)
    if _local_name(root.tag) != "Envelope":
        raise ValueError("Expected a SOAP Envelope")

    body = next((node for node in root if _local_name(node.tag) == "Body"), None)
    if body is None or len(body) != 1:
        raise ValueError("Expected one SOAP operation in the Body")

    operation = body[0]
    fields = {
        _local_name(node.tag): node.text or ""
        for node in operation
    }
    return _local_name(operation.tag), fields


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok", "service": "aquaco-mock"}


@app.post("/soap")
async def soap(request: Request) -> Response:
    await asyncio.sleep(_delay_seconds())
    try:
        operation, fields = _parse_soap_request(await request.body())
    except ElementTree.ParseError:
        return _fault("AQUA-4001", "Malformed XML request")
    except ValueError as exc:
        return _fault("AQUA-4001", str(exc))

    if operation == "GetWaterBill":
        if _failure_is_enabled("inquiry"):
            return _fault("AQUA-1001", "Water bill inquiry is unavailable")
        account_number = fields.get("AccountNumber", "")
        if not account_number:
            return _fault("AQUA-4002", "AccountNumber is required")
        return _success(
            operation,
            {
                "AccountNumber": account_number,
                "BillAmount": f"{_bill_amount():.2f}",
                "Status": "FOUND",
            },
        )

    if operation == "PayWaterBill":
        if _failure_is_enabled("payment"):
            return _fault("AQUA-2001", "Water bill payment is unavailable")
        invoice_number = fields.get("InvoiceNumber", "")
        account_number = fields.get("AccountNumber", "")
        if not invoice_number or not account_number:
            return _fault(
                "AQUA-4002", "InvoiceNumber and AccountNumber are required"
            )
        try:
            payment_amount = _amount(
                fields.get("PaymentAmount", ""), setting="PaymentAmount"
            )
            bill_amount = _bill_amount()
        except ValueError as exc:
            return _fault("AQUA-4003", str(exc))
        if payment_amount > bill_amount:
            return _fault(
                "AQUA-3001", "PaymentAmount cannot exceed the outstanding bill"
            )
        return _success(
            operation,
            {
                "InvoiceNumber": invoice_number,
                "AccountNumber": account_number,
                "PaymentAmount": f"{payment_amount:.2f}",
                "PaymentStatus": "CONFIRMED",
            },
        )

    return _fault("AQUA-4004", f"Unsupported SOAP operation: {operation}")
