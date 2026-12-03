# Analytics on large datasets: measured

How long the usual dashboard visuals take on large datasets, measured with `tools/analytics_benchmark.py`, and what
the result cache saves. Run it again on your own server after changing hardware or the settings below; the numbers
below are from one development PC and only show the order of size.

```bash
python tools/analytics_benchmark.py                                         # 100 000 and 1 000 000 rows
python tools/analytics_benchmark.py --rows 100000 1000000 5000000 10000000  # the sizes in this page
```

The tool works in its own temporary folders (your data and `.env` are not touched) and writes
`perf-results/analytics-bench.json` and `.md`.

## What it measures

A generated **Sales** dataset (Date over 5 years, Branch with 50 values, Customer with 20 000 values, Amount,
Channel) saved as Parquet, the way an import saves it, plus a small **Branches** dataset (Code, Region) related to
it in the model (Sales.Branch → Branches.Code, many-to-one). The visuals:

| Visual | What it asks |
|---|---|
| total | One KPI: sum of Amount |
| by_branch | Sum of Amount by Branch |
| by_month | Sum of Amount by month of Date |
| distinct | Distinct customers by Region of the related Branches dataset (a join through the model) |
| top_n | The 10 customers with the biggest Amount, filtered to 3 branches |
| detail | 500 rows without summarising, filtered on Amount |

**Cold** is a run with the cache off: what the first viewer of a dashboard waits for (median and slowest of 3).
**Cached** is the same visual answered from the result cache: what the next viewers wait for.

## Results

Windows 11, 16 logical CPUs, Python 3.13, the default `ANALYTICS_MEMORY_LIMIT=1GB` and `ANALYTICS_THREADS=2`.
Times in milliseconds, inside the service (no network or browser).

| Rows | Parquet | total | by_branch | by_month | distinct (join) | top_n | detail | cached (any) |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 100 000 | 1.5 MB | 21 | 22 | 28 | 27 | 25 | 23 | 1–2 |
| 1 000 000 | 15 MB | 25 | 26 | 56 | 40 | 34 | 25 | 1–2 |
| 5 000 000 | 74 MB | 54 | 76 | 264 | 143 | 107 | 43 | 1–2 |
| 10 000 000 | 147 MB | 95 | 102 | 487 | 234 | 184 | 35 | 1–5 |

What this shows:

- Up to a million rows every visual answers in well under 0.1 s; a dashboard of ten visuals is ready in about a
  third of a second.
- From 5 million rows the visuals that group by a date bucket (by_month) or count distinct values through a join
  are the slow ones, and they grow with the row count: about half a second at 10 million.
- A cached answer takes 1–2 ms at any size, because it needs no query and no database connection.

## The result cache

Every visual's answer is kept in the service's memory, keyed on its SQL and parameters. The SQL names the
dataset's Parquet file, and a refresh writes a new file, so a refreshed dataset is never answered from old rows.
Answers longer than 20 000 rows are not kept.

| Setting | Default | Meaning |
|---|---|---|
| `ANALYTICS_QUERY_CACHE_SECONDS` | 300 | How long an answer is kept; 0 turns the cache off |
| `ANALYTICS_QUERY_CACHE_ENTRIES` | 200 | Most answers kept; the least recently used goes first |

The cache is per instance: with several instances each keeps its own, and a filter change is a new answer.
Saved DAX and SQL queries in Analytics are not cached.

## When a dataset is too large

- Summarise in the dataset's query or in a pipeline (for example one row per day and branch instead of one per
  sale): the visuals then read thousands of rows instead of millions.
- Raise `ANALYTICS_THREADS` and `ANALYTICS_MEMORY_LIMIT` on a server with more CPUs and memory: the cold times fall
  roughly with the threads.
- Keep the join preview in mind: it shows the joined row count before a visual is built.
