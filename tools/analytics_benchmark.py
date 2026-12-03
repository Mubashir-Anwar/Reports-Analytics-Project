"""Analytics on large datasets: how long typical visuals take, measured, cold and from the result cache.

    python tools/analytics_benchmark.py                          # 100 000 and 1 000 000 rows (a few seconds)
    python tools/analytics_benchmark.py --rows 100000 5000000    # sizes of your own
    python tools/analytics_benchmark.py --repeat 5 --out bench   # more runs per visual, results in ./bench

It works in its OWN temporary folders (the project's data and .env are not touched). For each size it writes a
generated "Sales" dataset as Parquet (with the same column description an import makes) and a small "Branches"
dataset related to it, then asks the query engine the visuals a dashboard usually has:

    total      one KPI: sum of Amount
    by_branch  sum of Amount by Branch (text, 50 values)
    by_month   sum of Amount by month of Date
    distinct   distinct customers by Region of the related Branches dataset (a join through the model)
    top_n      the 10 customers with the biggest Amount, filtered to 3 branches
    detail     500 rows without summarising, filtered

Each visual runs --repeat times with the result cache off (the cold number: what the first viewer waits) and once
more after a cached run (what the next viewers wait). The numbers go to <out>/analytics-bench.json and .md: the
median and the slowest cold run, the cached time, rows read and the Parquet file size, with the machine described.
Settings that change the numbers: ANALYTICS_MEMORY_LIMIT, ANALYTICS_THREADS (defaults 1GB and 2).
"""
from __future__ import annotations

import argparse
import json
import os
import platform
import shutil
import statistics
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

SOURCE = {"connectionId": "benchmark", "queryLanguage": "sql", "querySource": {"query": "generated"}}
VISUALS = {
    "total": {"values": [{"column": "Amount", "agg": "sum"}]},
    "by_branch": {"groupBy": [{"column": "Branch"}], "values": [{"column": "Amount", "agg": "sum"}]},
    "by_month": {"groupBy": [{"column": "Date", "bucket": "month"}], "values": [{"column": "Amount", "agg": "sum"}]},
    "distinct": {"groupBy": [{"column": "Region", "dataset": "BRANCHES"}], "values": [{"column": "Customer", "agg": "distinct"}]},
    "top_n": {"groupBy": [{"column": "Customer"}], "values": [{"column": "Amount", "agg": "sum"}],
              "filters": [{"column": "Branch", "op": "in", "values": ["B01", "B02", "B03"]}],
              "sort": [{"by": "value:0", "dir": "desc"}], "limit": 10},
    "detail": {"detail": True, "columns": [{"column": "Date"}, {"column": "Branch"}, {"column": "Customer"}, {"column": "Amount"}],
               "filters": [{"column": "Amount", "op": "gt", "values": [900]}], "limit": 500},
}


def make_parquet(con, path: Path, rows: int) -> None:
    con.execute(f"""
        COPY (
          SELECT TIMESTAMP '2020-01-01' + to_seconds(CAST(i * 7919 % 157680000 AS BIGINT)) AS "Date",
                 'B' || lpad(CAST(i % 50 + 1 AS VARCHAR), 2, '0') AS "Branch",
                 'C' || CAST(i * 31 % 20000 AS VARCHAR) AS "Customer",
                 round((i * 37 % 100000) / 100.0, 2) AS "Amount",
                 CAST(i % 7 AS INTEGER) AS "Channel"
          FROM range({int(rows)}) AS r(i)
        ) TO '{str(path).replace(chr(92), "/")}' (FORMAT PARQUET)""")


def run(sizes: list[int], repeat: int, out: Path) -> dict:
    work = Path(tempfile.mkdtemp(prefix="rs-bench-"))
    os.environ.update({"REPORTING_DATA_DIR": str(work / "data"), "REPORTING_ANALYTICS_DIR": str(work / "analytics"),
                       "REPORTING_STORAGE": "files", "REPORTING_SKIP_ENV_FILE": "1"})
    (work / "analytics").mkdir(parents=True)
    from backend.app.analytics import engine, importer, store  # noqa: PLC0415 - after the folders are set

    results = []
    try:
        con = importer.connect()
        branches = work / "analytics" / "ds_bbbbbbbbbbbb-00000000.parquet"
        con.execute(f"""COPY (SELECT 'B' || lpad(CAST(i + 1 AS VARCHAR), 2, '0') AS "Code",
                              ['North', 'South', 'East', 'West'][i % 4 + 1] AS "Region" FROM range(50) AS r(i))
                        TO '{str(branches).replace(chr(92), "/")}' (FORMAT PARQUET)""")
        store.save_dataset({"id": "ds_bbbbbbbbbbbb", "name": "Branches", "folder": "Analytics", **SOURCE, "file": branches.name, "status": "ready",
                            "rowCount": 50, "columns": importer.merge_columns(importer.describe(branches), [])})
        for index, rows in enumerate(sizes):
            dataset_id = f"ds_{index:012x}"
            path = work / "analytics" / f"{dataset_id}-{index:08x}.parquet"
            started = time.monotonic()
            make_parquet(con, path, rows)
            write_s = time.monotonic() - started
            store.save_dataset({"id": dataset_id, "name": f"Sales {rows:,}", "folder": "Analytics", **SOURCE, "file": path.name, "status": "ready",
                                "rowCount": rows, "columns": importer.merge_columns(importer.describe(path), [])})
            store.save_relationship({"id": f"rel_{index:012x}", "fromDataset": dataset_id, "fromColumn": "Branch",
                                     "toDataset": "ds_bbbbbbbbbbbb", "toColumn": "Code", "cardinality": "many-to-one",
                                     "active": True})
            for name, visual in VISUALS.items():
                query = json.loads(json.dumps(visual).replace("BRANCHES", "ds_bbbbbbbbbbbb"))
                query = store.clean_visual({"dataset": dataset_id, **query}, name)
                os.environ["ANALYTICS_QUERY_CACHE_SECONDS"] = "0"
                cold, error, answer = [], "", {}
                for _ in range(repeat):
                    clock = time.monotonic()
                    answer = engine.run([query])[0]
                    cold.append((time.monotonic() - clock) * 1000)
                    if answer.get("error"):
                        error = answer["error"]
                        break
                os.environ["ANALYTICS_QUERY_CACHE_SECONDS"] = "300"
                engine.clear_cache()
                engine.run([query])
                clock = time.monotonic()
                cached = engine.run([query])[0]
                warm = (time.monotonic() - clock) * 1000
                results.append({"rows": rows, "visual": name, "coldMedianMs": round(statistics.median(cold), 1),
                                "coldMaxMs": round(max(cold), 1), "cachedMs": round(warm, 2), "fromCache": bool(cached.get("cached")),
                                "rowsBack": answer.get("rowCount", 0), "fileMb": round(path.stat().st_size / 1e6, 2),
                                "writeSeconds": round(write_s, 1), **({"error": error} if error else {})})
                print(f"{rows:>11,}  {name:<10} cold {results[-1]['coldMedianMs']:>9.1f} ms (max {results[-1]['coldMaxMs']:.1f})"
                      f"  cached {warm:>7.2f} ms{'  ERROR ' + error if error else ''}", flush=True)
        con.close()
    finally:
        shutil.rmtree(work, ignore_errors=True)
    machine = {"python": platform.python_version(), "system": f"{platform.system()} {platform.release()}",
               "cpus": os.cpu_count(), "memoryLimit": os.getenv("ANALYTICS_MEMORY_LIMIT", "1GB"),
               "threads": os.getenv("ANALYTICS_THREADS", "2")}
    report = {"machine": machine, "repeat": repeat, "results": results}
    out.mkdir(parents=True, exist_ok=True)
    (out / "analytics-bench.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    lines = ["# Analytics benchmark", "", f"Machine: {machine}", "",
             "| Rows | Visual | Cold median ms | Cold max ms | Cached ms | Rows back | Parquet MB |", "|---:|---|---:|---:|---:|---:|---:|"]
    lines += [f"| {r['rows']:,} | {r['visual']} | {r['coldMedianMs']} | {r['coldMaxMs']} | {r['cachedMs']} | {r['rowsBack']} | {r['fileMb']} |"
              for r in results]
    (out / "analytics-bench.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--rows", type=int, nargs="+", default=[100_000, 1_000_000])
    parser.add_argument("--repeat", type=int, default=3)
    parser.add_argument("--out", default="perf-results")
    args = parser.parse_args()
    report = run(args.rows, max(1, args.repeat), Path(args.out))
    failed = [r for r in report["results"] if r.get("error")]
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
