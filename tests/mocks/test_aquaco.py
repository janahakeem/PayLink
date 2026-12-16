from time import perf_counter
from xml.etree import ElementTree

from fastapi.testclient import TestClient

from mocks.aquaco.app import app

client = TestClient(app)
SOAP_NS = "http://schemas.xmlsoap.org/soap/envelope/"


def _request(operation: str) -> str:
    return (
        f'<soap:Envelope xmlns:soap="{SOAP_NS}"><soap:Body>{operation}'
        "</soap:Body></soap:Envelope>"
    )


def _find_text(document: str, name: str) -> str | None:
    root = ElementTree.fromstring(document)
    return next(
        (node.text for node in root.iter() if node.tag.rsplit("}", 1)[-1] == name),
        None,
    )


def test_inquiry_uses_soap_fields_and_takes_two_to_four_seconds(monkeypatch):
    monkeypatch.setenv("AQUACO_DELAY_SECONDS", "2")
    started_at = perf_counter()

    response = client.post(
        "/soap",
        content=_request("<GetWaterBill><AccountNumber>ACC-123</AccountNumber></GetWaterBill>"),
        headers={"Content-Type": "text/xml"},
    )

    elapsed = perf_counter() - started_at
    assert response.status_code == 200
    assert _find_text(response.text, "AccountNumber") == "ACC-123"
    assert _find_text(response.text, "BillAmount") == "275.00"
    assert 2 <= elapsed < 4


def test_payment_above_bill_amount_returns_aquaco_error_code(monkeypatch):
    monkeypatch.setenv("AQUACO_BILL_AMOUNT", "100.00")

    async def no_delay(_: float) -> None:
        return None

    monkeypatch.setattr("mocks.aquaco.app.asyncio.sleep", no_delay)

    response = client.post(
        "/soap",
        content=_request(
            "<PayWaterBill><InvoiceNumber>INV-1</InvoiceNumber>"
            "<AccountNumber>ACC-123</AccountNumber>"
            "<PaymentAmount>100.01</PaymentAmount></PayWaterBill>"
        ),
        headers={"Content-Type": "text/xml"},
    )

    assert response.status_code == 500
    assert _find_text(response.text, "Code") == "AQUA-3001"


def test_configured_payment_failure_returns_a_distinct_error_code(monkeypatch):
    monkeypatch.setenv("AQUACO_FAILURE_MODE", "payment")

    async def no_delay(_: float) -> None:
        return None

    monkeypatch.setattr("mocks.aquaco.app.asyncio.sleep", no_delay)

    response = client.post(
        "/soap",
        content=_request(
            "<PayWaterBill><InvoiceNumber>INV-1</InvoiceNumber>"
            "<AccountNumber>ACC-123</AccountNumber>"
            "<PaymentAmount>50.00</PaymentAmount></PayWaterBill>"
        ),
        headers={"Content-Type": "text/xml"},
    )

    assert response.status_code == 500
    assert _find_text(response.text, "Code") == "AQUA-2001"
