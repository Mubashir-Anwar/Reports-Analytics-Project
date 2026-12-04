"""How old a dashboard's data is: a dataset is out of date when its refresh failed or it missed its schedule."""
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend.app.analytics.refresher import freshness  # noqa: E402

NOW = datetime(2026, 12, 3, 12, 0, tzinfo=timezone.utc)


def _ago(minutes: float) -> str:
    return (NOW - timedelta(minutes=minutes)).isoformat()


def test_a_failed_refresh_makes_the_data_out_of_date():
    found = freshness({"refreshedAt": _ago(5), "lastError": "The adapter did not answer"}, NOW)
    assert found["stale"] and "failed" in found["staleReason"] and "did not answer" in found["staleReason"]


def test_a_missed_schedule_makes_the_data_out_of_date():
    hourly = {"refreshEveryMinutes": 60}
    assert not freshness({**hourly, "refreshedAt": _ago(100)}, NOW)["stale"]          # within two intervals + 10 min
    late = freshness({**hourly, "refreshedAt": _ago(200)}, NOW)
    assert late["stale"] and "every 60 min" in late["staleReason"] and "3 hours" in late["staleReason"]


def test_data_imported_once_is_not_called_old_unless_asked(monkeypatch):
    once = {"refreshedAt": _ago(60 * 24 * 30)}
    assert not freshness(once, NOW)["stale"]
    monkeypatch.setenv("ANALYTICS_STALE_HOURS", "24")
    found = freshness(once, NOW)
    assert found["stale"] and "30 days" in found["staleReason"]
    assert not freshness({"refreshedAt": _ago(60)}, NOW)["stale"]


def test_demo_data_and_never_refreshed_data_are_not_flagged():
    assert not freshness({"sample": True, "lastError": "x"}, NOW)["stale"]
    assert not freshness({}, NOW)["stale"]
