import json
from datetime import timedelta

import pytest

from app.notifications.config import build_retry_policy, load_notification_config


def test_production_profile_uses_10s_1m_5m():
    policy = build_retry_policy(load_notification_config(), "production")
    assert policy.delays == (
        timedelta(seconds=10),
        timedelta(minutes=1),
        timedelta(minutes=5),
    )
    assert policy.max_retries == 3


def test_test_profile_uses_10_20_30_ms():
    policy = build_retry_policy(load_notification_config(), "test")
    assert policy.delays == (
        timedelta(milliseconds=10),
        timedelta(milliseconds=20),
        timedelta(milliseconds=30),
    )


def test_unknown_profile_is_rejected():
    with pytest.raises(ValueError):
        build_retry_policy(load_notification_config(), "staging")


def test_delays_come_from_the_file_not_from_code(tmp_path):
    path = tmp_path / "notifications.json"
    path.write_text(
        json.dumps({"retry_delays_ms": {"production": [1000, 2000]}}),
        encoding="utf-8",
    )
    policy = build_retry_policy(load_notification_config(path), "production")
    assert policy.delays == (timedelta(seconds=1), timedelta(seconds=2))
