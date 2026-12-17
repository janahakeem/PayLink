"""Factory pattern for constructing biller protocol adapters from configuration."""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any

from app.biller_integration.adapters.aquaco import AquaCoAdapter
from app.biller_integration.adapters.electroco import ElectroCoAdapter
from app.biller_integration.adapters.topupnet import TopUpNetAdapter
from app.biller_integration.domain.ports import (
    BillerAdapter,
    UnknownBillerAdapterError,
)

logger = logging.getLogger(__name__)

AdapterBuilder = Callable[[dict[str, Any], float, str], BillerAdapter]


def _build_electroco(
    entry: dict[str, Any], timeout_seconds: float, _callback_base_url: str
) -> BillerAdapter:
    api_version = entry.get("api_version", "v2")
    signing_secret = entry.get("signing_secret")
    if str(api_version).lower() == "v2" and not signing_secret:
        raise ValueError("ELECTROCO_SIGNING_SECRET is required for ElectroCo API v2")
    return ElectroCoAdapter(
        base_url=entry["base_url"],
        api_version=api_version,
        signing_secret=signing_secret,
        timeout_seconds=timeout_seconds,
    )


def _build_aquaco(
    entry: dict[str, Any], timeout_seconds: float, _callback_base_url: str
) -> BillerAdapter:
    return AquaCoAdapter(
        base_url=entry["base_url"],
        timeout_seconds=timeout_seconds,
    )


def _build_topupnet(
    entry: dict[str, Any], timeout_seconds: float, callback_base_url: str
) -> BillerAdapter:
    callback_path = entry.get("callback_path", "/api/v1/payments/callbacks/TOPUPNET")
    callback_url = entry.get("callback_url") or f"{callback_base_url.rstrip('/')}{callback_path}"
    return TopUpNetAdapter(
        base_url=entry["base_url"],
        callback_url=callback_url,
        timeout_seconds=timeout_seconds,
    )


class BillerAdapterFactory:
    """Extensible Factory mapping adapter_key + config to BillerAdapter instances."""

    def __init__(self) -> None:
        self._builders: dict[str, AdapterBuilder] = {
            "electroco": _build_electroco,
            "aquaco": _build_aquaco,
            "topupnet": _build_topupnet,
        }

    def register(self, adapter_key: str, builder: AdapterBuilder) -> None:
        self._builders[adapter_key.strip().lower()] = builder

    def build_all(
        self, config: dict[str, Any], *, allow_unavailable: bool = False
    ) -> dict[str, BillerAdapter]:
        timeout = float(config.get("timeout_seconds", 10.0))
        callback_base_url = str(config.get("callback_base_url", "http://localhost:8000"))
        adapters: dict[str, BillerAdapter] = {}
        for biller_code, entry in config.get("billers", {}).items():
            key = str(entry["adapter_key"]).strip().lower()
            try:
                builder = self._builders.get(key)
                if builder is None:
                    raise UnknownBillerAdapterError(
                        f"No adapter registered for key '{key}'"
                    )
                adapters[biller_code.strip().upper()] = builder(
                    entry, timeout, callback_base_url
                )
            except (ValueError, UnknownBillerAdapterError):
                if not allow_unavailable:
                    raise
                logger.warning("Biller %s adapter configuration is unavailable", biller_code)
        return adapters
