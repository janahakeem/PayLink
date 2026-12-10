import json
from datetime import timedelta
from pathlib import Path
from typing import Any

from app.notifications.domain.dispatcher import RetryPolicy

DEFAULT_PATH = Path(__file__).resolve().parents[2] / "config" / "notifications.json"


def load_notification_config(path: Path = DEFAULT_PATH) -> dict[str, Any]:
    with open(path, encoding="utf-8") as file:
        return json.load(file)


def build_retry_policy(
    config: dict[str, Any], profile: str = "production"
) -> RetryPolicy:
    profiles = config["retry_delays_ms"]
    if profile not in profiles:
        raise ValueError(f"Unknown notification profile: {profile}")
    return RetryPolicy(
        delays=tuple(timedelta(milliseconds=ms) for ms in profiles[profile])
    )
