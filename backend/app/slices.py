"""Years of data in one export, read a slice at a time.

A report with a "from" and a "to" date parameter can say, in its settings (editor_config["exportSlices"]):

    {"from": "StartDate", "to": "EndDate", "toIs": "inclusive" | "exclusive", "size": "month" | "week" | "day" | "year"}

A background or scheduled CSV / Excel export that has more records than a normal run (REPORT_MAX_ROWS) then runs the
report once per slice of that range (January, February, … for "month"), one after another, and writes every slice to
the same file. Each query reads one slice, so it stays as quick as a small report and holds little memory, however
many years the range covers; the file is the same as one big run. "toIs" says how the report's query uses the "to"
date: inclusive (date <= to) or exclusive (date < to), so no day is read twice or missed.
"""
from __future__ import annotations

import calendar
from datetime import date, datetime, timedelta
from typing import Any, Iterator

SIZES = ("day", "week", "month", "year")
MAX_SLICES = 5000


def _date(value: Any) -> date | None:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def config(definition: Any) -> dict[str, str] | None:
    """The report's slice setting, when it is complete and its parameters are still dates."""
    raw = (getattr(definition, "editor_config", None) or {}).get("exportSlices")
    if not isinstance(raw, dict):
        return None
    kinds = {spec.name: spec.kind for spec in getattr(definition, "parameters", ())}
    start, end = str(raw.get("from") or ""), str(raw.get("to") or "")
    if kinds.get(start) != "date" or kinds.get(end) != "date" or start == end:
        return None
    return {"from": start, "to": end, "toIs": "exclusive" if raw.get("toIs") == "exclusive" else "inclusive",
            "size": raw.get("size") if raw.get("size") in SIZES else "month"}


def clean(raw: Any, parameters: list[dict[str, Any]]) -> dict[str, str] | None:
    """Check a slice setting sent by the server page (None or {} turns it off). Raises ValueError."""
    if not raw:
        return None
    if not isinstance(raw, dict):
        raise ValueError("exportSlices must be an object")
    dates = {str(item.get("name")) for item in parameters if str(item.get("type") or item.get("kind") or "") == "date"}
    start, end = str(raw.get("from") or ""), str(raw.get("to") or "")
    if start not in dates or end not in dates:
        raise ValueError("Choose two date parameters of the report: the start and the end of the range")
    if start == end:
        raise ValueError("The start and the end must be two different parameters")
    if raw.get("toIs", "inclusive") not in ("inclusive", "exclusive"):
        raise ValueError("toIs must be inclusive or exclusive")
    if raw.get("size", "month") not in SIZES:
        raise ValueError("size must be day, week, month or year")
    return {"from": start, "to": end, "toIs": raw.get("toIs", "inclusive"), "size": raw.get("size", "month")}


def _next(day: date, size: str) -> date:
    if size == "day":
        return day + timedelta(days=1)
    if size == "week":
        return day + timedelta(days=7 - day.weekday())          # the next Monday
    if size == "year":
        return date(day.year + 1, 1, 1)
    last = calendar.monthrange(day.year, day.month)[1]
    return day.replace(day=last) + timedelta(days=1)             # the first of the next month


def windows(start: Any, end: Any, size: str = "month", to_is: str = "inclusive") -> list[tuple[date, date]]:
    """The (from, to) values of each slice, written the way the report reads "to". One slice when the range is
    short (or a date is missing); at most MAX_SLICES."""
    first, last = _date(start), _date(end)
    if first is None or last is None:
        return []
    stop = last if to_is == "exclusive" else last + timedelta(days=1)   # the first day not in the range
    if stop <= first:
        return [(first, last)]
    out: list[tuple[date, date]] = []
    day = first
    while day < stop and len(out) < MAX_SLICES:
        following = min(_next(day, size), stop)
        out.append((day, following if to_is == "exclusive" else following - timedelta(days=1)))
        day = following
    if day < stop:                                               # more slices than allowed: the rest in one
        out[-1] = (out[-1][0], last)
    return out


def sliced(read: Any, parameters: dict[str, Any], setting: dict[str, str]) -> Iterator[Any] | None:
    """Rows of every slice in order, reading one slice at a time; None when slicing does not apply (a single slice)."""
    parts = windows(parameters.get(setting["from"]), parameters.get(setting["to"]), setting["size"], setting["toIs"])
    if len(parts) < 2:
        return None

    def rows() -> Iterator[Any]:
        for start, end in parts:
            stream = read({**parameters, setting["from"]: start, setting["to"]: end})
            try:
                yield from stream
            finally:
                close = getattr(stream, "close", None)
                if close:
                    close()
    return rows()
