"""TDD tests for wiring Agent Commission payout on payment completion (US-17)."""

from datetime import datetime
from decimal import Decimal
from uuid import uuid4

from app.common.domain.clock import CAIRO_TZ
from app.fees.config import load_fee_config
from app.fees.domain.fee_calculator import FeeCalculator
from app.fees.domain.payout import CommissionPayoutService
from app.payments.domain.idempotency import PaymentService
from app.payments.domain.lifecycle import PaymentStatus
from app.payments.domain.pay_bill import PayBillCommand, PayBillService
from app.payments.domain.ports import BillerOutcome
from tests.payments.fakes import (
    FakeBiller,
    FakeFeeQuoter,
    FakeIdempotencyStore,
    FakeNotifier,
    FakeWallet,
)

PAID_AT = datetime(2026, 12, 13, 12, 0, tzinfo=CAIRO_TZ)


def _make_calculator(promotion: dict | None = None) -> FeeCalculator:
    config = load_fee_config()
    if promotion is not None:
        config["promotion"] = promotion
    return FeeCalculator(config)


def test_agent_payment_completed_credits_forty_percent_commission():
    wallet = FakeWallet(Decimal("1000.00"))
    calculator = _make_calculator()
    payout = CommissionPayoutService(calculator, wallet)
    pay_bill = PayBillService(
        payments=PaymentService(
            store=FakeIdempotencyStore(),
            wallet=wallet,
            biller=FakeBiller(BillerOutcome.CONFIRMED),
            clock=lambda: PAID_AT,
        ),
        fees=calculator,
        notifier=FakeNotifier(),
        commission_payout=payout,
    )
    agent_id = uuid4()
    agent_wallet = uuid4()

    result = pay_bill.pay(
        PayBillCommand(
            customer_id=uuid4(),
            wallet_id=agent_wallet,
            biller="ElectroCo",
            bill_reference="METER-100",
            amount=Decimal("350.00"),
            idempotency_key="agent-pay-1",
            paid_at=PAID_AT,
            agent_id=agent_id,
        )
    )

    assert result.status is PaymentStatus.COMPLETED
    # ElectroCo fee is 2.50 EGP -> 40% commission = 1.00 EGP
    assert wallet.credits == [
        (agent_wallet, Decimal("1.00"), "COMMISSION", f"COMM-{result.payment_id}")
    ]


def test_replayed_agent_payment_does_not_credit_duplicate_commission():
    wallet = FakeWallet(Decimal("1000.00"))
    calculator = _make_calculator()
    payout = CommissionPayoutService(calculator, wallet)
    pay_bill = PayBillService(
        payments=PaymentService(
            store=FakeIdempotencyStore(),
            wallet=wallet,
            biller=FakeBiller(BillerOutcome.CONFIRMED),
            clock=lambda: PAID_AT,
        ),
        fees=calculator,
        notifier=FakeNotifier(),
        commission_payout=payout,
    )
    cmd = PayBillCommand(
        customer_id=uuid4(),
        wallet_id=uuid4(),
        biller="ElectroCo",
        bill_reference="METER-100",
        amount=Decimal("350.00"),
        idempotency_key="agent-pay-replay",
        paid_at=PAID_AT,
        agent_id=uuid4(),
    )

    first = pay_bill.pay(cmd)
    second = pay_bill.pay(cmd)

    assert first.payment_id == second.payment_id
    assert second.replayed is True
    assert len(wallet.credits) == 1


def test_non_agent_or_non_completed_or_zero_fee_credits_no_commission():
    wallet = FakeWallet(Decimal("1000.00"))
    promo = {"biller": "ElectroCo", "start": "2026-12-01", "end": "2026-12-31"}
    promo_calc = _make_calculator(promotion=promo)
    payout = CommissionPayoutService(promo_calc, wallet)

    # 1) Customer payment (agent_id=None) -> no commission
    customer_service = PayBillService(
        payments=PaymentService(
            store=FakeIdempotencyStore(),
            wallet=wallet,
            biller=FakeBiller(BillerOutcome.CONFIRMED),
            clock=lambda: PAID_AT,
        ),
        fees=FakeFeeQuoter(Decimal("2.50")),
        notifier=FakeNotifier(),
        commission_payout=payout,
    )
    customer_service.pay(
        PayBillCommand(
            customer_id=uuid4(),
            wallet_id=uuid4(),
            biller="ElectroCo",
            bill_reference="M-1",
            amount=Decimal("100.00"),
            idempotency_key="cust-1",
            paid_at=PAID_AT,
        )
    )

    # 2) Agent payment that fails -> no commission
    failed_service = PayBillService(
        payments=PaymentService(
            store=FakeIdempotencyStore(),
            wallet=wallet,
            biller=FakeBiller(BillerOutcome.REFUSED),
            clock=lambda: PAID_AT,
        ),
        fees=FakeFeeQuoter(Decimal("2.50")),
        notifier=FakeNotifier(),
        commission_payout=payout,
    )
    failed_service.pay(
        PayBillCommand(
            customer_id=uuid4(),
            wallet_id=uuid4(),
            biller="ElectroCo",
            bill_reference="M-2",
            amount=Decimal("100.00"),
            idempotency_key="agent-fail",
            paid_at=PAID_AT,
            agent_id=uuid4(),
        )
    )

    # 3) Agent payment with 0.00 promotional fee -> no commission
    promo_service = PayBillService(
        payments=PaymentService(
            store=FakeIdempotencyStore(),
            wallet=wallet,
            biller=FakeBiller(BillerOutcome.CONFIRMED),
            clock=lambda: PAID_AT,
        ),
        fees=promo_calc,
        notifier=FakeNotifier(),
        commission_payout=payout,
    )
    promo_service.pay(
        PayBillCommand(
            customer_id=uuid4(),
            wallet_id=uuid4(),
            biller="ElectroCo",
            bill_reference="M-3",
            amount=Decimal("100.00"),
            idempotency_key="agent-promo",
            paid_at=PAID_AT,
            agent_id=uuid4(),
        )
    )

    assert wallet.credits == []


def test_commission_rounding_half_up_to_two_decimals():
    wallet = FakeWallet(Decimal("1000.00"))
    calculator = _make_calculator()
    payout = CommissionPayoutService(calculator, wallet)
    wallet_id = uuid4()
    payment_id = uuid4()

    # 40% of 1.55 = 0.62; 40% of 1.51 = 0.604 -> 0.60; 40% of 1.525 = 0.610
    # 40% of 1.5125 -> 0.605 -> rounded half up to 0.61
    credited = payout.award_if_eligible(
        agent_wallet_id=wallet_id,
        payment_id=payment_id,
        status=PaymentStatus.COMPLETED.value,
        fee=Decimal("1.5125"),
    )

    assert credited == Decimal("0.61")
    assert wallet.credits == [
        (wallet_id, Decimal("0.61"), "COMMISSION", f"COMM-{payment_id}")
    ]
