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
  and one place in the run queue. There is no result cache: each request reads the Parquet files from local disk
  (fast for the usual dataset sizes, not measured here for very large ones); large datasets should be summarised in
  their query or in a pipeline, and the join preview shows the joined row count before a visual is built. "Auto refresh" in the viewer asks again on a timer (at most every 10 s).

## Reports and the Query workspace

* The Query workspace runs one query on one data adapter (live, first rows). To combine it with another adapter,
  press **Make a dataset** and relate it in the Analytics model.
* Report designs keep their main query and sub-datasets per adapter (each may name its own adapter); they are not
  joined with each other. Cross-adapter reports are a follow-up: a report would read an Analytics dataset/visual.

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
