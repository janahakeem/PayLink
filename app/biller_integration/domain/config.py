"""Configuration loader for biller adapters and timeouts."""

import json
import os
from copy import deepcopy
from pathlib import Path
from typing import Any

from app.payments.domain.retry_policy import BILLER_TIMEOUT

DEFAULT_CONFIG_PATH = Path(__file__).resolve().parents[3] / "config" / "billers.json"

_DOCKER_DEFAULT_URLS = {
    "ELECTROCO": "http://electroco-mock:8000",
    "AQUACO": "http://aquaco-mock:8000/soap",
    "TOPUPNET": "http://topupnet-mock:8000",
}


def _in_container() -> bool:
    return Path("/.dockerenv").exists()


def load_biller_config(path: str | Path | None = None) -> dict[str, Any]:
    config_path = Path(path) if path is not None else DEFAULT_CONFIG_PATH
    raw = json.loads(config_path.read_text(encoding="utf-8"))
    cfg = deepcopy(raw)

    timeout_raw = os.getenv("BILLER_TIMEOUT_SECONDS")
    if timeout_raw is not None:
        cfg["timeout_seconds"] = float(timeout_raw)
    else:
        cfg.setdefault("timeout_seconds", BILLER_TIMEOUT.total_seconds())

    callback_base = os.getenv("PAYLINK_CALLBACK_BASE_URL")
    if callback_base:
        cfg["callback_base_url"] = callback_base.rstrip("/")
    elif _in_container() and cfg.get("callback_base_url") == "http://localhost:8000":
        cfg["callback_base_url"] = "http://app:8000"

    billers = cfg.setdefault("billers", {})
    for code, entry in billers.items():
        upper_code = code.upper()
        env_url = os.getenv(f"{upper_code}_URL")
        if env_url:
            entry["base_url"] = env_url
        elif _in_container() and upper_code in _DOCKER_DEFAULT_URLS:
            entry["base_url"] = _DOCKER_DEFAULT_URLS[upper_code]

    if "ELECTROCO" in billers:
        electro = billers["ELECTROCO"]
        if os.getenv("ELECTROCO_API_VERSION"):
            electro["api_version"] = os.getenv("ELECTROCO_API_VERSION")
        if os.getenv("ELECTROCO_SIGNING_SECRET"):
            electro["signing_secret"] = os.getenv("ELECTROCO_SIGNING_SECRET")

    return cfg
