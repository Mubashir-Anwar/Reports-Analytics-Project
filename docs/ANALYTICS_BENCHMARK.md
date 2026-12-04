# Analytics on large datasets: measured

This page answers four questions, with numbers measured by `tools/analytics_benchmark.py`:
- how much data Analytics supports;
- how fast a dashboard answers;
- what happens when many people open dashboards at once;
- how you can tell whether the data is up to date.

Run it again on your own server after changing hardware or settings. The numbers below come from one development PC
and show the order of size.

```bash
python tools/analytics_benchmark.py                                    # small + medium (about a minute)
python tools/analytics_benchmark.py --sizes small medium large --import-rows 1000000   # what this page shows
python tools/analytics_benchmark.py --users 1 10 25 50 --loads 5       # the many-people part
```

The tool works in its own temporary folders; your data and `.env` are not touched. It writes
`perf-results/analytics-bench.json` and `.md`.

## Supported sizes and what to expect

One instance on 16 logical CPUs with the defaults (`ANALYTICS_THREADS=2`, `ANALYTICS_MEMORY_LIMIT=1GB`):

| Size | Records in the biggest dataset | One visual, first viewer | A dashboard of 7 visuals | Many people at once |
|---|---:|---|---|---|
| **Small** | up to 100 000 | under 15 ms | about 0.1 s | 50 people: no wait you would notice |
| **Medium** | up to 1 000 000 | under 50 ms | about 0.1 s (1 person), 0.3 s (10), 0.7 s (25) | 50 people: median 1.8 s, p95 2.6 s |
| **Large** | up to 10 000 000 | 12–470 ms (a month bucket or a join is the slowest) | about 1.4 s | add instances, or summarise (below) |

- **Supported:** up to 10 million records per dataset (`ANALYTICS_IMPORT_MAX_ROWS`) and 150 MB of Parquet per dataset.
  Larger data works, but visuals that group by a date or join slow down as the records grow. Summarise it first.
- **The next viewer** of the same visual with the same filters is answered from the result cache in 1–4 ms, at any size.
- **A refresh** does not stop anyone. With 25 people working while a 1-million-record dataset was refreshed, no answer
  failed. The dashboard took 1.1 s (median) and 2.4 s (p95) instead of 0.7 s and 1.0 s.

## What it measures

The tool makes a generated **Sales** dataset, saved as Parquet the way an import saves it:
- Date over 5 years;
- Branch, with 50 values;
- Customer, with 20 000 values;
- Amount and Channel.

Two small datasets stand for other data sources and are related to it in the model:
- **Branches** (Code, Region): Sales.Branch → Code, many-to-one;
- **Customers** (Id, Segment): Sales.Customer → Id, many-to-one.

| Part | What it does |
|---|---|
| import | The import's own write step (records → Parquet, the same code as a real import) on 1 000 000 records. Reading the records from your database comes on top. |
| visuals | Seven visuals, cold (the cache off: what the first viewer waits) and from the result cache |
| cross-filter | The same visuals with a dashboard filter through a join (Region = North), as when someone clicks a bar |
| many people | N people at once, each opening the whole dashboard 5 times with a branch filter of their own |
| refresh under load | 25 people at once while the dataset is refreshed: a new file is written and swapped in |

The visuals:

| Visual | What it asks |
|---|---|
| total | One KPI: sum of Amount |
| by_branch | Sum of Amount by Branch |
| by_month | Sum of Amount by month of Date |
| distinct | Distinct customers by Region of Branches (a join to a second source) |
| by_segment | Sum of Amount by Segment of Customers (a join to a third source, 20 000 rows) |
| top_n | The 10 customers with the biggest Amount, filtered to 3 branches |
| detail | 500 rows without summarising, filtered on Amount |

## Results

Windows 11, 16 logical CPUs, Python 3.13, `ANALYTICS_THREADS=2`, `ANALYTICS_MEMORY_LIMIT=1GB`. The times are
inside the service, in milliseconds, with no network or browser.

**Import (write step):** 1 000 000 records in 8.4 s, about **119 000 records per second** (2.3 MB of Parquet).

**Visuals, cold (median of 3):**

| Records | Parquet | total | by_branch | by_month | distinct (join) | by_segment (join) | top_n | detail | cached |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 100 000 | 1.5 MB | 5 | 5 | 11 | 11 | 12 | 8 | 7 | 1–2 |
| 1 000 000 | 15 MB | 9 | 12 | 44 | 26 | 35 | 21 | 9 | 1–2 |
| 10 000 000 | 147 MB | 60 | 80 | 467 | 241 | 336 | 177 | 12 | 2 |

**With a cross-filter (Region = North, through the join):**

| Records | total | by_branch | by_month | distinct | by_segment | top_n | detail | cached |
|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 100 000 | 7 | 8 | 11 | 9 | 13 | 9 | 9 | 2–4 |
| 1 000 000 | 14 | 15 | 29 | 17 | 26 | 21 | 12 | 2 |
| 10 000 000 | 95 | 98 | 258 | 104 | 201 | 141 | 15 | 2–3 |

A cross-filter makes a large dataset faster, not slower, because fewer rows are left to group.

**Many people at once (1 000 000 records, the whole dashboard each time):**

| People | Dashboard median | p95 | Visuals per second | Failed |
|---:|---:|---:|---:|---:|
| 1 | 111 ms | 111 ms | 63 | 0 |
| 10 | 327 ms | 405 ms | 216 | 0 |
| 25 | 658 ms | 993 ms | 254 | 0 |
| 50 | 1 786 ms | 2 552 ms | 175 | 0 |
| 25, during a refresh | 1 116 ms | 2 415 ms | 150 | 0 |

## Two changes this measurement led to

1. **Connections are kept.** Opening a DuckDB connection costs about 60 ms, which is more than most queries. A
   dashboard used to open one for every request. Now a finished request leaves its connection for the next one, up
   to `ANALYTICS_QUERIES_AT_ONCE` idle connections. A connection whose query was stopped or failed in an unexpected
   way is closed, never handed on.
2. **At most `ANALYTICS_QUERIES_AT_ONCE` queries run together** in one instance. The default is the CPUs divided by
   `ANALYTICS_THREADS`, and at least 2. Other queries wait their turn. One that waits longer than
   `ANALYTICS_QUERY_TIMEOUT_SECONDS` gets "The server is busy … try again".
   
   Without the limit, 50 people start 50 queries of 2 threads each on 16 CPUs: every query slows down, and the server
   finishes less in total. On the same machine and run back to back, the limit raised the work done with 50 people by
   about 40% and lowered the p95.

For more people than one instance serves well (above about 25 to 50 on a medium dataset), add web instances: see
"Many people at once" in DEPLOYMENT.md, and Admin → Capacity.

## Is the data up to date?

- **Under the dashboard's name:** "Data as of 2 hours ago", which is the oldest refresh of the datasets its visuals
  read. Point at it to see each dataset's last refresh.
- **When a dataset is out of date**, the line turns into a warning that names the dataset and the reason, and the
  visuals that read it show "⚠ out of date". A dataset is out of date when:
  - its last refresh failed, so the data shown is older than it should be;
  - it refreshes on a schedule, and its last good refresh is older than two of its intervals plus 10 minutes (a
    missed schedule);
  - it has no schedule, and it is older than `ANALYTICS_STALE_HOURS`. The default is 0, meaning never: data
    imported once is not called old unless you ask for it.
- **Each visual's ⓘ** lists its datasets, with their last refresh ("3 hours ago") and the reason when one is out of
  date.

## The result cache

Every visual's answer is kept in the service's memory, keyed on its SQL and parameters. The SQL names the
dataset's Parquet file, and a refresh writes a new file, so a refreshed dataset is never answered from old rows.
Answers longer than 20 000 rows are not kept.

| Setting | Default | Meaning |
|---|---|---|
| `ANALYTICS_QUERY_CACHE_SECONDS` | 300 | How long an answer is kept; 0 turns the cache off |
| `ANALYTICS_QUERY_CACHE_ENTRIES` | 200 | Most answers kept; the least recently used goes first |
| `ANALYTICS_QUERIES_AT_ONCE` | CPUs ÷ threads (at least 2) | Queries running together in one instance; also the idle connections kept |
| `ANALYTICS_STALE_HOURS` | 0 (never) | A dataset with no schedule is called out of date after this many hours |

The cache is per instance: with several instances each keeps its own, and a filter change is a new answer.
Saved DAX and SQL queries in Analytics are not cached.

## When a dataset is too large

- **Summarise** in the dataset's query or in a pipeline, for example one row per day and branch instead of one per
  sale. The visuals then read thousands of rows instead of millions. This helps most with date buckets and joins at
  10 million rows.
- **Raise `ANALYTICS_THREADS` and `ANALYTICS_MEMORY_LIMIT`** on a server with more CPUs and memory. One query gets
  faster, but fewer run at once: `ANALYTICS_QUERIES_AT_ONCE` follows from it.
- **Add web instances** for more people. Each one keeps its own cache and connections.
- **Check the join preview:** it shows the joined row count before a visual is built.
