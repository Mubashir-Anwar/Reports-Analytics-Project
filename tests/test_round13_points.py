"""Round 13: date ranges (start 00:00, end the whole day or until now, end not before start), a plain date for SQL
drivers, and a dashboard's own theme (checked keys only)."""
import sys
from datetime import date, datetime, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from backend.app.analytics.store import clean_theme  # noqa: E402
from backend.app.queries.mongo_query import DayValue, _date_boundary  # noqa: E402
from backend.app.queries.sql_query import prepare_sql  # noqa: E402


def _day(y, m, d, whole=True):
    value = DayValue(y, m, d)
    value.whole_day = whole
    return value


def test_start_is_midnight_and_end_is_the_whole_day():
    now = datetime(2026, 12, 8, 15, 30, tzinfo=timezone.utc)
    assert _date_boundary(_day(2026, 12, 1), "start", now) == datetime(2026, 12, 1, tzinfo=timezone.utc)
    end = _date_boundary(_day(2026, 12, 1), "end", now)
    assert (end.date(), end.hour, end.minute, end.second) == (date(2026, 12, 1), 23, 59, 59)


def test_end_today_means_until_now_and_the_option_can_leave_the_day_out():
    now = datetime(2026, 12, 8, 15, 30, tzinfo=timezone.utc)
    assert _date_boundary(_day(2026, 12, 8), "end", now) == now
    assert _date_boundary(_day(2026, 12, 5, whole=False), "end", now) == datetime(2026, 12, 5, tzinfo=timezone.utc)


def test_sql_gets_a_plain_date():
    sql, params = prepare_sql("select * from t where d <= $P{To}").bind({"To": _day(2026, 12, 1)})
    assert type(params["p_To"]) is date and params["p_To"] == date(2026, 12, 1)


def test_dashboard_theme_keeps_only_checked_values():
    assert clean_theme(None) == {}
    theme = clean_theme({"palette": "custom", "colors": ["#AABBCC", "#112233"], "font": "serif", "radius": 99, "gap": 1,
                         "border": False, "text": "#0A1A34", "unknown": "dropped"})
    assert theme == {"palette": "custom", "font": "serif", "radius": 28, "gap": 4, "text": "#0a1a34", "border": False,
                     "colors": ["#aabbcc", "#112233"]}
    for bad in ({"font": "comic"}, {"text": "red"}, {"colors": ["#123456"] * 9}, {"shadow": "deep"}, "dark"):
        with pytest.raises(ValueError):
            clean_theme(bad)
