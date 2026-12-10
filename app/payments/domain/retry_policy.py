"""Timing rules for biller answers and Unknown retries (brief 2.6). Pure logic."""

from datetime import datetime, timedelta

from app.common.domain.clock import require_aware

BILLER_TIMEOUT = timedelta(seconds=10)
RETRY_DELAYS = (timedelta(minutes=1), timedelta(minutes=5), timedelta(minutes=15))
MAX_RETRIES = len(RETRY_DELAYS)


def is_timed_out(sent_at: datetime, answered_at: datetime | None) -> bool:
    """True when the biller did not answer within 10 seconds, or never answered."""
    require_aware(sent_at)
    if answered_at is None:
        return True
    require_aware(answered_at)
    return answered_at - sent_at > BILLER_TIMEOUT


def next_retry_due(unknown_since: datetime, retry_count: int) -> datetime | None:
    """Time of the next re-check, measured from when the payment became Unknown.

    Returns None when all retries are used. The payment then waits for reconciliation.
    """
    require_aware(unknown_since)
    if retry_count >= MAX_RETRIES:
        return None
    return unknown_since + RETRY_DELAYS[retry_count]
