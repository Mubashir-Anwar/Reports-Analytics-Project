"""tools/perf_baseline.py without a service: the targets check, the report, percentiles, the test data and the targets file."""
import json
import sqlite3
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))

import perf_baseline as pb  # noqa: E402

RESULTS = {
    "profile": "quick", "at": "2026-11-30T08:00:00+00:00", "dataRows": 1000,
    "service": {"version": "0.3.0", "reportPlaces": 8, "storage": "files", "workers": 1},
    "machine": {"cpus": 4, "system": "Linux", "python": "3.12"},
    "exports": [{"name": "csv:200000", "format": "csv", "rows": 200000, "seconds": 2.0, "rowsPerSecond": 100000, "downloadSeconds": 0.1,
                 "megabytes": 12.0, "memoryGrowthMb": 20.0},
                {"name": "xlsx:50000", "format": "xlsx", "rows": 50000, "error": "failed"}],
    "runs": [{"name": "csv:10000", "format": "csv", "rows": 10000, "status": 200, "medianSeconds": 0.1, "kilobytes": 600, "memoryGrowthMb": 1},
             {"name": "pdf:2000", "format": "pdf", "rows": 2000, "status": 503, "medianSeconds": 0.2, "kilobytes": 0, "memoryGrowthMb": 0}],
    "atOnce": [{"callers": 16, "runs": 300, "runsPerSecond": 4.0, "p50": 0.5, "p95": 0.7, "p99": 0.8, "busy": 2, "errors": 1,
                "errorPercent": 0.33, "errorSamples": ["500"], "lightP95": 0.03, "memoryGrowthMb": 3}],
}
TARGETS = {"exportSeconds": {"csv:200000": 10, "xlsx:50000": 20}, "exportMemoryGrowthMb": {"csv:200000": 150},
           "runMedianSeconds": {"csv:10000": 1.0, "pdf:2000": 6.0}, "atOnceP95Seconds": {"16": 4.0},
           "atOnceMinRunsPerSecond": {"16": 5}, "atOnceMaxErrorPercent": 0, "lightP95Seconds": 1.0}


def test_each_target_is_checked_and_a_missing_or_failed_measurement_fails():
    rows = {row["check"]: row["result"] for row in pb.check(RESULTS, TARGETS)}
    assert rows["export csv:200000: seconds until ready"] == "PASS"
    assert rows["export xlsx:50000: seconds until ready"] == "FAIL"           # the export failed: no number
    assert rows["export csv:200000: memory growth MB"] == "PASS"
    assert rows["run csv:10000: median seconds"] == "PASS"
    assert rows["run pdf:2000: median seconds"] == "FAIL"                     # fast, but answered 503
    assert rows["16 at once: p95 seconds"] == "PASS"
    assert rows["16 at once: runs a second"] == "FAIL"                        # a minimum
    assert rows["16 at once: errors %"] == "FAIL"
    assert rows["16 at once: light request p95 seconds"] == "PASS"


def test_report_lists_everything():
    text = pb.markdown(RESULTS, pb.check(RESULTS, TARGETS))
    assert "| csv:200000 | 2.0 | 100000 |" in text and "error: failed" in text
    assert "| 16 | 300 | 4.0 |" in text and "## Targets (5 of 9 met)" in text


@pytest.mark.parametrize("values,share,expected", [([], 0.95, None), ([3.0], 0.5, 3.0), ([float(n) for n in range(1, 101)], 0.95, 95.0),
                                                   ([float(n) for n in range(1, 11)], 0.5, 5.0)])
def test_percentile(values, share, expected):
    assert pb.percentile(values, share) == expected


def test_the_test_data(tmp_path):
    path = tmp_path / "perf.sqlite"
    pb.make_database(path, 1234)
    with sqlite3.connect(path) as con:
        assert con.execute("SELECT count(*), min(id), max(id) FROM sales").fetchone() == (1234, 1, 1234)
        assert [c[1] for c in con.execute("PRAGMA table_info(sales)")] == pb.COLUMNS
    first = path.read_bytes()
    pb.make_database(tmp_path / "again.sqlite", 1234)
    assert (tmp_path / "again.sqlite").read_bytes() == first                   # the same records every time


def test_targets_file_names_only_what_the_profiles_measure():
    targets = json.loads(pb.TARGETS.read_text(encoding="utf-8"))
    for name, profile in pb.PROFILES.items():
        wanted = targets[name]
        exports = {f"{fmt}:{rows}" for fmt, rows in profile["exports"]}
        assert set(wanted["exportSeconds"]) == exports
        assert set(wanted["exportMemoryGrowthMb"]) <= exports
        assert set(wanted["atOnceP95Seconds"]) <= {str(n) for n in profile["stages"]}
        assert set(wanted["atOnceMinRunsPerSecond"]) <= {str(n) for n in profile["stages"]}
        assert set(wanted["runMedianSeconds"]) == {"csv:10000", "xlsx:10000", "pdf:2000"}


def test_several_workers_need_a_database_server(tmp_path):
    with pytest.raises(SystemExit, match="needs a database"):
        pb.Service(tmp_path, sys.executable, {}, workers=2)
    with pytest.raises(SystemExit, match="needs a database"):
        pb.Service(tmp_path, sys.executable, {"REPORTING_STORAGE": "sql", "REPORTING_STORAGE_URL": "sqlite:///x.db"}, workers=2)
