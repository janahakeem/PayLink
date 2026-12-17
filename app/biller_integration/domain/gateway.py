"""Routing gateway implementing Payment Processing's BillerPort over BillerAdapters."""

from __future__ import annotations

from collections.abc import Mapping
from decimal import Decimal

from app.biller_integration.domain.config import load_biller_config
from app.biller_integration.domain.factory import BillerAdapterFactory
from app.biller_integration.domain.ports import (
    BillerAdapter,
    BillerUnavailableError,
    InquiryResult,
    UnknownBillerAdapterError,
)
from app.payments.domain.ports import BillerCallResult, BillerOutcome


class RoutingBillerGateway:
    """Dispatches bill inquiries, payments, and status checks to the right adapter."""

    def __init__(self, adapters: Mapping[str, BillerAdapter]) -> None:
        self._adapters = {
            code.strip().upper(): adapter for code, adapter in adapters.items()
        }

    @classmethod
    def from_config(
        cls,
        config: dict | None = None,
        factory: BillerAdapterFactory | None = None,
    ) -> RoutingBillerGateway:
        resolved = config if config is not None else load_biller_config()
        resolved_factory = factory or BillerAdapterFactory()
        return cls(resolved_factory.build_all(resolved, allow_unavailable=True))

    def _get(self, biller_code: str) -> BillerAdapter:
        key = biller_code.strip().upper()
        adapter = self._adapters.get(key)
        if adapter is None:
            raise UnknownBillerAdapterError(f"No biller adapter configured for {biller_code}")
        return adapter

    def inquire(self, biller_code: str, bill_reference: str) -> InquiryResult:
        try:
            adapter = self._get(biller_code)
        except UnknownBillerAdapterError as exc:
            raise BillerUnavailableError(str(exc)) from exc
        return adapter.inquire(bill_reference)

    def send_payment(
        self,
        biller_code: str,
        payment_ref: str,
        bill_reference: str,
        amount: Decimal,
    ) -> BillerCallResult:
        try:
            adapter = self._get(biller_code)
        except UnknownBillerAdapterError as exc:
            # No external request was sent, so the hold can be released safely.
            return BillerCallResult(BillerOutcome.REFUSED, str(exc))
        return adapter.pay(payment_ref, bill_reference, amount)

    def query_payment(self, biller_code: str, payment_ref: str) -> BillerCallResult:
        try:
            adapter = self._get(biller_code)
        except UnknownBillerAdapterError as exc:
            # A prior request may have succeeded before the adapter was removed.
            return BillerCallResult(BillerOutcome.TIMEOUT, str(exc))
        return adapter.query(payment_ref)

    # BillerPort compatibility fallback (single-adapter or default routing)
    def send(
        self, payment_ref: str, bill_reference: str, amount: Decimal
    ) -> BillerOutcome:
        if len(self._adapters) == 1:
            adapter = next(iter(self._adapters.values()))
            return adapter.pay(payment_ref, bill_reference, amount).outcome
        raise UnknownBillerAdapterError(
            "biller_code is required when multiple biller adapters are registered"
        )

    def query(self, payment_ref: str) -> BillerOutcome:
        if len(self._adapters) == 1:
            adapter = next(iter(self._adapters.values()))
            return adapter.query(payment_ref).outcome
        raise UnknownBillerAdapterError(
            "biller_code is required when multiple biller adapters are registered"
        )
