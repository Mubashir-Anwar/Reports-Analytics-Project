# More data sources in a report, and Query connections

## More data sources (report Setup, step 5)

A report has its own data adapter and query (steps 2–4). Step 5, **More data sources**, adds further queries to the
same report. Most reports read one data adapter, so this step is **hidden** until the **More data sources** switch
at the top of Setup is ticked (the choice is remembered in this browser). While a report has a data source the step
always shows and the switch cannot be turned off. Each data source has:

- its own **data adapter** (any adapter you may use in the designer, or the report's own),
- its own **query** (SQL, or a MongoDB aggregation in any of the usual forms), its **fields** (Read fields) and its
  **parameters**,
- a choice of **how the report uses it**:
  - **Relate it to the report's records.** The **Relation** says which report field matches which field of the
    data source, e.g. `OrderId = order_id` (up to three pairs, all must match). Choose the fields to add and their
    names in the report (`name` → `CustomerName`). They become fields of the report: text fields, groups, sorting,
    charts and the Excel/CSV columns can use them like any other field.
    - A small drawing shows the relation: **1 · Main data** (the report's adapter and query) → the matching fields →
      **2 · the data source** (its adapter, and how many fields it adds).
    - **How it runs** lists the order of the reads for this relation (below).
    - **▶ Try the relation** reads the first records (up to 20, with the parameters' test values) and shows how many
      found a match, with five of them. "0 found a match" usually means the two fields hold different things (an ID
      on one side, a name on the other).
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

## Design canvas: the data line

The strip above the page (with the design steps) starts with a line about the report's data: the data adapter and
its type, the collection (MongoDB), the first line of the query (point at it for the whole query, click it to open
the query) and how many fields and joined data sources there are. **Change** opens Setup. A report without data says
so and offers **Choose data in Setup**.

## Query: open and disconnect data sources

The list on the left shows only the data sources that are **open** in Query. **▤ Open** (or **Open data source**
when the list is empty, or a card on the start page) lists every saved data source with a search; choosing one
connects it and adds it to the list. **＋ New** adds a new database, file or sheet. The open data sources come back
(and are read again) when Query is opened next time in the same browser.

Opening a data source connects it: a green dot appears on its database icon and the line above the tree says how many
are connected.

- **⏏** next to a connected adapter (or right-click → **Disconnect**) closes it: it leaves the list and what Query
  read from it (collections, tables, schema) is forgotten. A data source that failed to connect has ⏏ too. Open tabs stay open; a builder or diagram tab of that adapter
  shows **Connect** to read it again.
- **Disconnect all** (above the tree, or right-click → **Disconnect all**) does this for every connected adapter.
- A disconnected data source is still saved: open it again from **▤ Open**.

## Navigation bar

The bar opens when the mouse comes onto it, without moving anything: every link and button stays where it was, the
names fold down as captions under the icons, and the bar grows downwards over the page. So the link the mouse is
heading for (Admin, for example) stays under the mouse.
