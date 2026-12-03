# Several data adapters in one dashboard

Analytics can put data from different data adapters (a SQL Server table, a MongoDB collection, a CSV file…) in
one visual, one dataset preview or one dashboard. This page says how it works, what is supported and where the
limits are.

## How it works: a controlled, staged fetch

A live join across two databases in one query is not safe: the two databases have no shared transaction, one
side's limits and timeouts would not apply to the other, and a slow side would hold the other open. So Analytics
never joins live. Instead:

1. **Fetch (per adapter).** Each dataset runs its own read-only query on its own data adapter — with that adapter's
   permissions, query checks, row limit (`ANALYTICS_IMPORT_MAX_ROWS`) and timeout. The records are written to a
   Parquet file on the server. This is the "import" or "refresh" of the dataset.
2. **Relate (the model).** Relationships say which column of one dataset matches which column of another
   (`Orders.CustomerId = Customers.CustomerId`), with a cardinality.
3. **Join (DuckDB, read-only).** A visual's query runs on the Parquet files in an in-memory DuckDB database.
   Field names are checked against the datasets' columns and quoted; every value is a bound parameter. Each query
   has a memory limit, a thread limit, a time limit (`ANALYTICS_QUERY_TIMEOUT_SECONDS`) and a row limit
   (`ANALYTICS_QUERY_MAX_ROWS`). Nothing is written to any data adapter.

The data a visual shows is therefore as fresh as each dataset's last refresh. Every tile says where its data comes
from and when each dataset was last refreshed.

## Supported combinations

| Dataset source                         | Joins with                                  | Notes |
|----------------------------------------|---------------------------------------------|-------|
| SQL adapters (PostgreSQL, MySQL, SQL Server, Oracle, SQLite, DuckDB) | any other dataset | through the staged fetch |
| MongoDB (aggregation JSON, mongosh, JavaScript, Python) | any other dataset | nested fields are flattened (`customer.city`) |
| Uploaded files (.csv, .json, .xlsx, SQLite / DuckDB files), Google Sheets | any other dataset | |
| Pipelines (ETL / ELT) and Python datasets | any other dataset | they read other datasets, not adapters |

The same datasets, and so the same combinations, can be joined in a report or in the Query workspace through the
**Analytics model** data source (see "Reports and the Query workspace" below).

Key columns of different types: text and numbers are joined as text (a MongoDB `"42"` matches a SQL `42`).
A yes/no column cannot be a key, and a date cannot be joined with a number: the relationship is refused.

| Cardinality  | Engine support |
|--------------|----------------|
| many-to-one (`*:1`) | Supported: the usual join (many rows point at one row of a list). |
| one-to-one (`1:1`)  | Supported. |
| one-to-many (`1:*`) | Supported. When a visual starts on the "one" side, its rows repeat per match: the visual shows a warning that totals of that side count rows more than once. |
| many-to-many (`*:*`) | Joins and tables only. Sums, averages, counts and medians across it are **refused** (rows would count twice); distinct counts, minimum and maximum work. |

## Paths and ambiguity

A visual starts on one dataset and reaches the others along the shortest chain of **active** relationships.
When two chains are equally short (a loop in the model, such as Customers → Regions → Managers and Customers →
Segments → Managers) the engine does **not** pick one: the visual answers with the choices, the dashboard editor
shows "Choose how to join", and the chosen relationships are saved in the tile (`paths`). A relationship that is
switched off or deleted later makes the visual ask again.

## Validation

`GET /api/analytics/model/validate` (Analytics → Model → Check) reports:

* relationships whose dataset or key column is gone (the query changed),
* key columns whose types cannot be joined,
* two active relationships between the same datasets,
* loops (visuals crossing them must choose a path),
* many-to-many relationships,
* related datasets without data,
* with `?data=true`: keys that do not match on the data, and a cardinality that differs from the data.

Before a relationship is saved, `POST /api/analytics/relationships/check` compares the keys on the data.

## Join preview

`POST /api/analytics/model/preview` `{dataset, columns, filters?, paths?}` returns the first records of each dataset,
the relationships followed, the joined records (up to 50), the joined row count and data warnings (keys not found on
the other side, repeated rows). The visual editor shows it under **Join → Preview the join**.

## Dashboards

* Tiles can use different datasets and adapters.
* A slicer or a click filters every tile it reaches through the model. A tile the filter cannot reach keeps its
  data and says why under **ⓘ** ("Customers is not related to Monthly targets in the model").
* Each tile's ⓘ shows its data sources (adapter name and type — never an address or password), the last refresh,
  the relationships it follows, and warnings.
* All tiles of a dashboard are answered in one request (`query-batch`, at most 40 tiles) with one DuckDB connection
  and one place in the run queue. Answers are kept in a result cache for 5 minutes (ANALYTICS_QUERY_CACHE_SECONDS);
  a refresh writes a new Parquet file, and the cache key names the file, so a refreshed dataset is always read again.
  `python tools/analytics_benchmark.py` measures typical visuals on generated datasets of the sizes you give (cold
  and cached; the numbers of this machine are in docs/ANALYTICS_BENCHMARK.md). Very large datasets should still be
  summarised in their query or in a pipeline, and the join preview shows the joined row count before a visual is built. "Auto refresh" in the viewer asks again on a timer (at most every 10 s).

## Reports and the Query workspace: the "Analytics model" data source

Reports and the Query workspace can read several data adapters in one query through a built-in data source,
**Analytics model** (id `analytics-model`, `backend/app/analytics/report_source.py`). Its tables are the Analytics
datasets, each imported from its own adapter, so one SQL query can join MongoDB, SQL and file data.

```
Designer report / sub-dataset ─┐                          ┌─ Orders.parquet     (imported from a SQL adapter)
Query workspace SQL tab ───────┼─ SQL ($P{…}, $X{IN …}) ──┤─ Customers.parquet  (imported from a MongoDB adapter)
Report Server run / export ────┘   in-process DuckDB,     └─ Products.parquet   (uploaded file …)
                                   read-only, locked
```

* **Choose it** like any data adapter: Designer → Setup → Data adapter (group "Built in"), a sub-dataset's adapter,
  or Query → Data sources. It has no address and no password and is the same on every server, so publishing a report
  needs no adapter mapping. It is listed only when the Analytics part is on.
* **Write SQL** (DuckDB SQL): each dataset is a table under its name (or its id), e.g.
  `SELECT c."Segment", SUM(o."Amount") FROM "Orders" o JOIN "Customers" c ON o."CustomerId" = c."CustomerId" WHERE c."Segment" = $P{Segment} GROUP BY 1`.
  Parameters are bound as values, never pasted into the SQL.
* **⋈ Join datasets…** (Query and Designer) writes the JOIN for you from the model's relationships: tick the dataset
  the rows come from, then the ones to add. They are joined along the shortest chain of active relationships
  (LEFT JOIN, keys of different kinds compared as text). When two chains are equally short the dialog asks which one
  to follow. Datasets that are not related are refused with a message; write that JOIN by hand.
* **Where the data comes from:** under the SQL (Query results, Designer Setup) "Data from N datasets · M data
  adapters" lists each dataset, its adapter (name and type only) and its last refresh.
* **Fresh as the last refresh:** the data is what each dataset imported at its last refresh (manual or scheduled in
  Analytics), not live. A report that must be live reads its own adapter directly, as before.
* **Safety:** one reading statement (the report SQL checks); DuckDB has no external access, may read only the
  datasets' own Parquet files, cannot write and cannot change its settings; the report's time limit applies, and
  the usual row limits (preview, run, background export).
* **Who sees what:** in the Designer and the Query workspace a signed-in user sees and reads only the datasets of
  folders where they have at least the Run permission. Publishing a report that reads the model is refused when its
  queries name a dataset the publisher may not see. A published report then runs like a report on any other
  adapter: the report's own folder permission decides who may run it (API keys, schedules and embedded reports have
  no user whose dataset rights could be checked).

API: `POST /api/query/sql/schema|run` with `connectionId: "analytics-model"` (the run answer adds `sources`),
`POST /api/query/model/datasets`, `POST /api/query/model/join {datasets: [ids], paths}` (answers `{sql}` or
`{ambiguous: {dataset, options}}`), `POST /api/query/model/sources {sql}`. A report definition simply has
`"connectionId": "analytics-model", "queryLanguage": "sql"`.

## Sample dashboards

Analytics → Home → **Sample dashboards** adds four dashboards to the `/Samples` folder. Their data is **synthetic**
(made up by `backend/app/analytics/samples.py` with fixed formulas) and comes with the datasets, so they open on a
new server without any database. Their data adapters (`demo-sql`, `demo-mongodb`) exist on no server, so the sample
datasets cannot be refreshed; add the samples again to restore them.

| Dashboard | Purpose | Datasets | Relationships |
|-----------|---------|----------|---------------|
| Sales overview (demo) | KPIs, monthly trend, revenue by category and channel, region slicer, click-to-filter | Orders, Branches, Products | Orders→Branches, Orders→Products |
| Branches and products (demo) | Branch and category comparison, top products table, category slicer; a target tile the filters do not reach (says why) | Orders, Branches, Products, Monthly targets | as above; Monthly targets is related to nothing on purpose |
| Customers across databases (demo) | The multi-adapter join: SQL orders × MongoDB customers × MongoDB support tickets, segment slicer, detail table | Orders (SQL), Customers (MongoDB), Support tickets (MongoDB), Products | Orders→Customers, Support tickets→Customers |
| Support desk (demo) | Ticket trend, status and priority breakdowns, average resolution time, detail table, priority slicer | Support tickets | — |

Setup: sign in with the Analytics and Designer rights → Analytics → Home → Sample dashboards → **Add all** (or Add
one). Installing again keeps what is there; `POST /api/analytics/samples/install {"replace": true}` rebuilds them.
Like any dashboard, a sample can be downloaded as a `.mdash` file (with its data) and uploaded to another server.

## API compatibility

All changes are additive: old visuals, dashboards, relationships and `.mdash` files work unchanged.

* Visuals accept an optional `paths`; results have new fields `path`, `warnings`, `sources`, and each
  `ignoredFilters` item has a `reason`. An ambiguous visual answers 422 with `ambiguous: {dataset, options}`.
* Relationships accept an optional `note`; `.mdash` files now also carry each relationship's `id`, `cardinality`
  and `active` (older files without them still import as many-to-one, active).
* No new tables or collections: the system database needs no migration.
