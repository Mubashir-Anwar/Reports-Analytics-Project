"""Analytics on large datasets: import, dashboard visuals, cross-filters, joins and many users at once, measured.

    python tools/analytics_benchmark.py                               # small + medium (about a minute)
    python tools/analytics_benchmark.py --sizes small medium large    # 100 000, 1 000 000 and 10 000 000 rows
    python tools/analytics_benchmark.py --rows 250000 5000000         # sizes of your own
    python tools/analytics_benchmark.py --users 1 10 25 50 --loads 5  # the many-users part
    python tools/analytics_benchmark.py --out bench                   # results in ./bench (default perf-results)

It works in its own temporary folders; the project's data and .env are not touched.

For each size it writes a generated **Sales** dataset, the way an import saves it, plus two small datasets in the
model that stand for other data sources:
- **Branches** (Code, Region), from Sales.Branch;
- **Customers** (Id, Segment), from Sales.Customer.

It then measures five things.

1. **import**: the import's own write step (records → Parquet, `importer.write_parquet`) on --import-rows records,
   reported as records per second. The time to read the records from your database comes on top of this.
2. **visuals**: what a dashboard usually asks, with the result cache off (cold) and from the cache.
       total      one KPI: sum of Amount
       by_branch  sum of Amount by Branch (text, 50 values)
       by_month   sum of Amount by month of Date
       distinct   distinct customers by Region of Branches (a join through the model)
       by_segment sum of Amount by Segment of Customers (a join to a second source, 20 000 rows)
       top_n      the 10 customers with the biggest Amount, filtered to 3 branches
       detail     500 rows without summarising, filtered
3. **cross-filter**: the same visuals with a dashboard filter (one region, through the join), as when someone
   clicks a bar.
4. **users**: N people at once, each loading the whole dashboard --loads times with a filter of their own
   (cache on, so some answers repeat). Gives the dashboard load time (median and p95) and visuals per second.
   Done on the --users-size dataset (default: the largest size up to 1 000 000 rows).
5. **refresh under load**: the same with 25 people (or the largest N) while that dataset is refreshed (a new file
   written and swapped in). Shows the load time during a refresh and that no answer fails.

The numbers go to <out>/analytics-bench.json and .md, with the machine described.
ANALYTICS_MEMORY_LIMIT and ANALYTICS_THREADS (defaults 1GB and 2) change them.
"""
from __future__ import annotations

import argparse
import json
import os
import platform
import random
import shutil
import statistics
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

SIZES = {"small": 100_000, "medium": 1_000_000, "large": 10_000_000}
SOURCE = {"connectionId": "benchmark", "queryLanguage": "sql", "querySource": {"query": "generated"}}
BRANCHES, CUSTOMERS = "ds_bbbbbbbbbbbb", "ds_cccccccccccc"
VISUALS = {
    "total": {"values": [{"column": "Amount", "agg": "sum"}]},
    "by_branch": {"groupBy": [{"column": "Branch"}], "values": [{"column": "Amount", "agg": "sum"}]},
    "by_month": {"groupBy": [{"column": "Date", "bucket": "month"}], "values": [{"column": "Amount", "agg": "sum"}]},
    "distinct": {"groupBy": [{"column": "Region", "dataset": BRANCHES}], "values": [{"column": "Customer", "agg": "distinct"}]},
    "by_segment": {"groupBy": [{"column": "Segment", "dataset": CUSTOMERS}], "values": [{"column": "Amount", "agg": "sum"}]},
    "top_n": {"groupBy": [{"column": "Customer"}], "values": [{"column": "Amount", "agg": "sum"}],
              "filters": [{"column": "Branch", "op": "in", "values": ["B01", "B02", "B03"]}],
              "sort": [{"by": "value:0", "dir": "desc"}], "limit": 10},
    "detail": {"detail": True, "columns": [{"column": "Date"}, {"column": "Branch"}, {"column": "Customer"}, {"column": "Amount"}],
               "filters": [{"column": "Amount", "op": "gt", "values": [900]}], "limit": 500},
}
CROSS_FILTER = {"column": "Region", "dataset": BRANCHES, "op": "in", "values": ["North"]}


def _sql_path(path: Path) -> str:
    return str(path).replace("\\", "/")


def make_parquet(con, path: Path, rows: int, seed: int = 0) -> None:
    con.execute(f"""
        COPY (
          SELECT TIMESTAMP '2020-01-01' + to_seconds(CAST((i + {seed}) * 7919 % 157680000 AS BIGINT)) AS "Date",
                 'B' || lpad(CAST(i % 50 + 1 AS VARCHAR), 2, '0') AS "Branch",
                 'C' || CAST(i * 31 % 20000 AS VARCHAR) AS "Customer",
                 round(((i + {seed}) * 37 % 100000) / 100.0, 2) AS "Amount",
                 CAST(i % 7 AS INTEGER) AS "Channel"
          FROM range({int(rows)}) AS r(i)
        ) TO '{_sql_path(path)}' (FORMAT PARQUET)""")


def generated_records(rows: int):
    """Records as a data adapter hands them to the import (dicts, one per record)."""
    for i in range(rows):
        yield {"Date": f"2023-{i % 12 + 1:02d}-{i % 28 + 1:02d}T10:00:00", "Branch": f"B{i % 50 + 1:02d}",
               "Customer": f"C{i * 31 % 20000}", "Amount": round((i * 37 % 100000) / 100.0, 2), "Channel": i % 7}


def _median(values: list[float]) -> float:
    return round(statistics.median(values), 1) if values else 0.0


def _p95(values: list[float]) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    return round(ordered[min(len(ordered) - 1, int(round(0.95 * (len(ordered) - 1))))], 1)


class Bench:
    def __init__(self, work: Path):
        self.work = work
        from backend.app.analytics import engine, importer, store  # noqa: PLC0415 - after the folders are set
        self.engine, self.importer, self.store = engine, importer, store
        self.con = importer.connect()

    def save(self, dataset_id: str, name: str, path: Path, rows: int) -> None:
        self.store.save_dataset({"id": dataset_id, "name": name, "folder": "Analytics", **SOURCE, "file": path.name,
                                 "status": "ready", "rowCount": rows, "refreshedAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                                 "columns": self.importer.merge_columns(self.importer.describe(path), [])})

    def dimensions(self) -> None:
        branches = self.work / "analytics" / f"{BRANCHES}-00000000.parquet"
        self.con.execute(f"""COPY (SELECT 'B' || lpad(CAST(i + 1 AS VARCHAR), 2, '0') AS "Code",
                              ['North', 'South', 'East', 'West'][i % 4 + 1] AS "Region" FROM range(50) AS r(i))
                        TO '{_sql_path(branches)}' (FORMAT PARQUET)""")
        self.save(BRANCHES, "Branches", branches, 50)
        customers = self.work / "analytics" / f"{CUSTOMERS}-00000000.parquet"
        self.con.execute(f"""COPY (SELECT 'C' || CAST(i AS VARCHAR) AS "Id",
                              ['Retail', 'Corporate', 'Government', 'SME', 'Online'][i % 5 + 1] AS "Segment"
                              FROM range(20000) AS r(i)) TO '{_sql_path(customers)}' (FORMAT PARQUET)""")
        self.save(CUSTOMERS, "Customers", customers, 20_000)

    def fact(self, index: int, rows: int) -> tuple[str, Path, float]:
        dataset_id = f"ds_{index:012x}"
        path = self.work / "analytics" / f"{dataset_id}-{index:08x}.parquet"
        started = time.monotonic()
        make_parquet(self.con, path, rows)
        seconds = time.monotonic() - started
        self.save(dataset_id, f"Sales {rows:,}", path, rows)
        for rel, (column, target, to_column) in enumerate((("Branch", BRANCHES, "Code"), ("Customer", CUSTOMERS, "Id"))):
            self.store.save_relationship({"id": f"rel_{index:010x}{rel:02x}", "fromDataset": dataset_id, "fromColumn": column,
                                          "toDataset": target, "toColumn": to_column, "cardinality": "many-to-one", "active": True})
        return dataset_id, path, seconds

    def query(self, dataset_id: str, name: str, extra_filter: dict | None = None) -> dict:
        visual = json.loads(json.dumps(VISUALS[name]))
        if extra_filter:
            visual["filters"] = [*visual.get("filters", []), extra_filter]
        return self.store.clean_visual({"dataset": dataset_id, **visual}, name)

    def timed(self, query: dict) -> tuple[float, dict]:
        clock = time.monotonic()
        answer = self.engine.run([query])[0]
        return (time.monotonic() - clock) * 1000, answer

    # ------------------------------------------------------------- the parts
    def import_speed(self, rows: int) -> dict:
        target = self.work / "analytics" / "import-test.parquet"
        started = time.monotonic()
        written = self.importer.write_parquet(generated_records(rows), target, rows + 1)
        seconds = time.monotonic() - started
        size = target.stat().st_size
        target.unlink(missing_ok=True)
        return {"rows": written, "seconds": round(seconds, 2), "rowsPerSecond": int(written / seconds) if seconds else 0,
                "fileMb": round(size / 1e6, 2)}

    def visuals(self, dataset_id: str, rows: int, path: Path, repeat: int, cross: bool) -> list[dict]:
        found = []
        for name in VISUALS:
            query = self.query(dataset_id, name, CROSS_FILTER if cross else None)
            os.environ["ANALYTICS_QUERY_CACHE_SECONDS"] = "0"
            cold, error, answer = [], "", {}
            for _ in range(repeat):
                ms, answer = self.timed(query)
                cold.append(ms)
                if answer.get("error"):
                    error = answer["error"]
                    break
            os.environ["ANALYTICS_QUERY_CACHE_SECONDS"] = "300"
            self.engine.clear_cache()
            self.engine.run([query])
            warm, cached = self.timed(query)
            found.append({"rows": rows, "visual": name, "crossFilter": cross, "coldMedianMs": _median(cold),
                          "coldMaxMs": round(max(cold), 1), "cachedMs": round(warm, 2), "fromCache": bool(cached.get("cached")),
                          "rowsBack": answer.get("rowCount", 0), "fileMb": round(path.stat().st_size / 1e6, 2),
                          "joins": len(answer.get("path") or []), "filtersSkipped": len(answer.get("ignoredFilters") or []),
                          **({"error": error} if error else {})})
            if cross and answer.get("ignoredFilters"):   # a cross-filter that does not reach the visual is a wrong number
                found[-1]["error"] = f"the cross-filter was not applied: {answer['ignoredFilters']}"
            mark = "cross " if cross else "      "
            print(f"{rows:>11,} {mark}{name:<10} cold {found[-1]['coldMedianMs']:>8.1f} ms (max {found[-1]['coldMaxMs']:.1f})"
                  f"  cached {warm:>6.2f} ms{'  ERROR ' + error if error else ''}", flush=True)
        return found

    def one_load(self, dataset_id: str, rng: random.Random) -> tuple[float, int]:
        """One person opens the dashboard: every visual, with a branch filter of their own."""
        branch = f"B{rng.randint(1, 50):02d}"
        clock = time.monotonic()
        # like the dashboard: every visual in one request (one engine.run, one connection)
        answers = self.engine.run([self.query(dataset_id, name, {"column": "Branch", "op": "in", "values": [branch]})
                                   for name in VISUALS])
        return (time.monotonic() - clock) * 1000, sum(1 for answer in answers if answer.get("error"))

    def users(self, dataset_id: str, rows: int, people: int, loads: int, refresh: Path | None = None) -> dict:
        os.environ["ANALYTICS_QUERY_CACHE_SECONDS"] = "300"
        self.engine.clear_cache()
        times: list[float] = []
        failures = 0
        lock = threading.Lock()
        refreshed: dict = {}

        def person(seed: int) -> None:
            nonlocal failures
            rng = random.Random(seed)
            for _ in range(loads):
                ms, failed = self.one_load(dataset_id, rng)
                with lock:
                    times.append(ms)
                    failures += failed

        def refresh_now() -> None:              # a refresh: a new file written, then the dataset points at it
            time.sleep(0.2)
            clock = time.monotonic()
            make_parquet(self.con.cursor(), refresh, rows, seed=1)
            self.save(dataset_id, f"Sales {rows:,}", refresh, rows)
            refreshed["seconds"] = round(time.monotonic() - clock, 2)

        started = time.monotonic()
        with ThreadPoolExecutor(max_workers=people + 1) as pool:
            jobs = [pool.submit(person, seed) for seed in range(people)]
            if refresh is not None:
                jobs.append(pool.submit(refresh_now))
            for job in jobs:
                job.result()
        wall = time.monotonic() - started
        result = {"rows": rows, "people": people, "loads": len(times), "dashboardMedianMs": _median(times),
                  "dashboardP95Ms": _p95(times), "visualsPerSecond": round(len(times) * len(VISUALS) / wall, 1),
                  "failedVisuals": failures, "duringRefresh": refresh is not None}
        if refreshed:
            result["refreshSeconds"] = refreshed["seconds"]
        label = " during a refresh" if refresh is not None else ""
        print(f"{rows:>11,}  {people:>3} people{label}: dashboard median {result['dashboardMedianMs']} ms, "
              f"p95 {result['dashboardP95Ms']} ms, {result['visualsPerSecond']} visuals/s, failed {failures}", flush=True)
        return result


def run(sizes: list[int], repeat: int, out: Path, people: list[int], loads: int, users_size: int | None,
        import_rows: int) -> dict:
    work = Path(tempfile.mkdtemp(prefix="rs-bench-"))
    os.environ.update({"REPORTING_DATA_DIR": str(work / "data"), "REPORTING_ANALYTICS_DIR": str(work / "analytics"),
                       "REPORTING_STORAGE": "files", "REPORTING_SKIP_ENV_FILE": "1"})
    (work / "analytics").mkdir(parents=True)
    report: dict = {"results": [], "imports": [], "users": []}
    try:
        bench = Bench(work)
        print(f"import: {import_rows:,} records through the import's write step …", flush=True)
        report["imports"].append(bench.import_speed(import_rows))
        print(f"   {report['imports'][-1]['rowsPerSecond']:,} records/s ({report['imports'][-1]['seconds']} s)", flush=True)
        bench.dimensions()
        made: dict[int, tuple[str, Path]] = {}
        for index, rows in enumerate(sizes):
            dataset_id, path, _ = bench.fact(index, rows)
            made[rows] = (dataset_id, path)
            report["results"] += bench.visuals(dataset_id, rows, path, repeat, cross=False)
            report["results"] += bench.visuals(dataset_id, rows, path, repeat, cross=True)
        target = users_size or max([s for s in sizes if s <= 1_000_000] or [min(sizes)])
        if target not in made:
            dataset_id, path, _ = bench.fact(len(sizes), target)
            made[target] = (dataset_id, path)
        dataset_id, path = made[target]
        for count in people:
            report["users"].append(bench.users(dataset_id, target, count, loads))
        busiest = 25 if 25 in people else max(people)
        report["users"].append(bench.users(dataset_id, target, busiest, loads,
                                           refresh=path.with_name(f"{dataset_id}-ffffffff.parquet")))
        bench.con.close()
    finally:
        shutil.rmtree(work, ignore_errors=True)
    report["machine"] = {"python": platform.python_version(), "system": f"{platform.system()} {platform.release()}",
                         "cpus": os.cpu_count(), "memoryLimit": os.getenv("ANALYTICS_MEMORY_LIMIT", "1GB"),
                         "threads": os.getenv("ANALYTICS_THREADS", "2")}
    report["repeat"] = repeat
    out.mkdir(parents=True, exist_ok=True)
    (out / "analytics-bench.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    (out / "analytics-bench.md").write_text(markdown(report), encoding="utf-8")
    return report


def markdown(report: dict) -> str:
    lines = ["# Analytics benchmark", "", f"Machine: {report['machine']}", "", "## Import (write step)", "",
             "| Records | Seconds | Records/s | Parquet MB |", "|---:|---:|---:|---:|"]
    lines += [f"| {i['rows']:,} | {i['seconds']} | {i['rowsPerSecond']:,} | {i['fileMb']} |" for i in report["imports"]]
    lines += ["", "## Visuals (ms)", "", "| Rows | Visual | Cross-filter | Cold median | Cold max | Cached | Rows back | Parquet MB |",
              "|---:|---|---|---:|---:|---:|---:|---:|"]
    lines += [f"| {r['rows']:,} | {r['visual']} | {'yes' if r['crossFilter'] else ''} | {r['coldMedianMs']} | {r['coldMaxMs']} | "
              f"{r['cachedMs']} | {r['rowsBack']} | {r['fileMb']} |" for r in report["results"]]
    lines += ["", "## Many people at once (the whole dashboard)", "",
              "| Rows | People | During a refresh | Loads | Median ms | p95 ms | Visuals/s | Failed |", "|---:|---:|---|---:|---:|---:|---:|---:|"]
    lines += [f"| {u['rows']:,} | {u['people']} | {'yes (' + str(u.get('refreshSeconds')) + ' s)' if u['duringRefresh'] else ''} | "
              f"{u['loads']} | {u['dashboardMedianMs']} | {u['dashboardP95Ms']} | {u['visualsPerSecond']} | {u['failedVisuals']} |"
              for u in report["users"]]
    return "\n".join(lines) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--sizes", nargs="+", choices=list(SIZES), default=None, help="small, medium, large")
    parser.add_argument("--rows", type=int, nargs="+", default=None, help="sizes of your own (records)")
    parser.add_argument("--repeat", type=int, default=3, help="cold runs per visual")
    parser.add_argument("--users", type=int, nargs="+", default=[1, 10, 25, 50], help="people at once")
    parser.add_argument("--loads", type=int, default=5, help="dashboard loads per person")
    parser.add_argument("--users-size", type=int, default=None, help="dataset rows for the many-people part")
    parser.add_argument("--import-rows", type=int, default=200_000, help="records for the import part")
    parser.add_argument("--out", default="perf-results")
    args = parser.parse_args()
    sizes = args.rows or [SIZES[name] for name in (args.sizes or ["small", "medium"])]
    report = run(sorted(set(sizes)), max(1, args.repeat), Path(args.out), sorted(set(max(1, n) for n in args.users)),
                 max(1, args.loads), args.users_size, max(1000, args.import_rows))
    failed = [r for r in report["results"] if r.get("error")] + [u for u in report["users"] if u["failedVisuals"]]
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
