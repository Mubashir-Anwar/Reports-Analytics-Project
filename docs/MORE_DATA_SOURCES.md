# More data sources in a report, and Query connections

## More data sources (report Setup, step 5)

A report has its own data adapter and query (steps 2–4). Step 5, **More data sources**, adds further queries to the
same report. Each data source has:

- its own **data adapter** (any adapter you may use in the designer, or the report's own),
- its own **query** (SQL, or a MongoDB aggregation in any of the usual forms), its **fields** (Read fields) and its
  **parameters**,
- a choice of **how the report uses it**:
  - **Join into the report's records.** Match one to three key fields, e.g. `CustomerId = id`. Choose the fields to
    add and their names in the report (`name` → `CustomerName`). They become fields of the report: text fields,
    groups, sorting, charts and the Excel/CSV columns can use them like any other field.
  - **For a Table, Crosstab or Chart.** A component reads the data source's records instead of the report's: the
    Dataset tab of a Table or Crosstab, or **Reads** on the Chart tab.

Data sources are read **live**, every time the report runs (preview, run, background job, schedule, API, embed).
Nothing is copied or kept between runs. (For data refreshed on a schedule and joined many ways, use the Analytics
model data source instead: see `MULTI_SOURCE.md`.)

### How a join works

1. The report's own query runs as before.
2. Each joined data source runs **once** per run, with the same limits as a sub-dataset (read-only checks, the
   adapter's permissions and time limit, at most 5,000 records). A data source parameter takes the report parameter
   of the same name.
3. For each report record, the **first** data source record with the same key fills in the chosen fields (a lookup;
   later records with the same key are not used).
   - **Keep every report record** (left join): a record without a match gets empty fields.
   - **Keep only records that have a match** (inner join): a record without a match is left out.
4. Keys match loosely across databases: `7`, `7.0` and `"7"` match; a MongoDB ObjectId matches its hex text; an
   empty key never matches.

Rules the server checks when the report is saved or published:

- a key's report field must be a field of the report's **own** query (not a field another join added),
- each added field needs a valid, unique name; two data sources cannot fill the same field,
- 1 to 3 keys and 1 to 50 added fields per data source, at most 10 data sources per report,
- the data source query itself is checked like a report query (read-only, parameters defined).

A failing joined data source stops the run with "Data source *name*: …" (a Table or Chart with its own data source
prints the message, or draws an empty chart, instead).

### Saved form

In the report definition a joined data source is a dataset with a `join`:

```json
{"name": "Customers", "connectionId": "crm_pg", "queryLanguage": "sql",
 "querySource": "SELECT id, name, city FROM customers", "fields": ["id", "name", "city"], "parameters": [],
 "join": {"kind": "left", "on": [{"main": "CustomerId", "dataset": "id"}],
          "fields": [{"name": "name", "as": "CustomerName"}, {"name": "city", "as": "city"}]}}
```

The report's `columns` list the joined fields after its own fields. A chart element with `"datasetName"` draws that
data source's records (its category and value fields are then the data source's fields).

## Query: disconnecting data adapters

In Query, opening a data adapter connects it: a green dot appears on its database icon and the line above the tree
says how many are connected.

- **⏏** next to a connected adapter (or right-click → **Disconnect**) closes it: its tree folds and what Query read
  from it (collections, tables, schema) is forgotten. Open tabs stay open; a builder or diagram tab of that adapter
  shows **Connect** to read it again.
- **Disconnect all** (above the tree, or right-click → **Disconnect all**) does this for every connected adapter.

## Navigation bar

The bar opens when the mouse comes onto it, without moving anything: every link and button stays where it was, the
names fold down as captions under the icons, and the bar grows downwards over the page. So the link the mouse is
heading for (Admin, for example) stays under the mouse.
