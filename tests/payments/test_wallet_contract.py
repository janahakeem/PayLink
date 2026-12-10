from decimal import Decimal
from uuid import uuid4

import pytest

from app.common.errors import InsufficientFunds
from app.payments.domain.idempotency import PaymentService
from app.payments.domain.lifecycle import PaymentStatus
from app.payments.domain.ports import BillerOutcome, PaymentRequest
from tests.payments.fakes import FakeBiller, FakeIdempotencyStore


class ShortWallet:
    def hold(self, wallet_id, amount, payment_ref):
        raise InsufficientFunds("not enough available balance")


def test_real_insufficient_funds_error_becomes_rejected():
    service = PaymentService(
        store=FakeIdempotencyStore(),
        wallet=ShortWallet(),
        biller=FakeBiller(BillerOutcome.CONFIRMED),
    )
    request = PaymentRequest(
        uuid4(), "METER-1", Decimal("350.00"), Decimal("2.50"), "k-1"
    )
    assert service.submit(request).status is PaymentStatus.REJECTED


def test_wallet_id_must_be_uuid():
    with pytest.raises(TypeError):
        PaymentRequest(
            "11111111-1111-1111-1111-111111111111",
            "METER-1",
            Decimal("1.00"),
            Decimal("0.00"),
            "k-1",
        )
