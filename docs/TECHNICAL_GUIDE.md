# Technical guide — each part defined

This guide defines every part of **Analysis** for the people who build and run it: what the part is, where its code
lives, which API it uses, where it keeps its data, and which right opens it. What the parts do for a user is in
[USER_GUIDE.md](USER_GUIDE.md); the layers, the rules for new code and the security model are in
[../ARCHITECTURE.md](../ARCHITECTURE.md); settings in [SETTINGS.md](SETTINGS.md).

## 0. The whole in one page

- **One service:** FastAPI (`backend/app/`) serves the API and the built React pages (`ui/app/`, built from
  `frontend/`). `backend/app/main.py` builds the app through `factory.py`; each area registers its router from
  `backend/app/routers/`.
- **Two kinds of storage:**
  - the **system storage** (`REPORTING_STORAGE`: `files`, `sql`, `mongodb` or `postgresql`) holds the product's
    own records: users, reports, dashboards, schedules, logs;
  - the **data sources** are the customer's databases and files, read only, never written.
- **Every route is behind sign-in.** `security/access.py` checks the session cookie (or an API key / signed link for
  the public routes) and the right of the area before a router runs.

| Part | Page | Frontend | Backend routers | Right |
|---|---|---|---|---|
| Home | `/home` | `src/home/` | `home.py` | any signed-in user |
| Navigation bar, Team chat, Ask AI | every page | `src/shared/NavBar.jsx`, `TeamBar.jsx`, `AskAi.jsx` | `team.py`, `ai.py` | any / `ai` |
| Data sources | in each part, Admin | `src/shared/adapters.jsx`, `DataSourcesPanel.jsx`, `SourceForm.jsx` | `connections.py` | the area's right; `admin`: all |
| Query | `/query` | `src/query/` | `query_workspace.py`, `saved_queries.py` | `query` (+ `views`) |
| Designer | `/designer` | `src/` (top level) | `designer.py`, `workspace.py`, `repository.py`, `report_layouts.py` | `designer` |
| Analytics | `/analytics` | `src/analytics/` | `analytics.py`, `embed.py` | `analytics` (+ `python`, `pipelines`) |
| Server | `/server` | `src/server/` | `server_portal.py`, `jobs.py`, `deliveries.py` | `server` |
| Admin | `/admin` | `src/admin/` | `users.py`, `api_keys.py`, `automations.py`, `flows.py`, `monitoring.py`, `server_logs.py`, `admin_tools.py`, `system.py` | `admin` |
| Report access | `/generate/…`, `/ui` | `ui/` (runner) | `generate.py`, `public_api.py` | signed link, API key, `runner` |

Rights (`backend/app/constants.py`, `USER_RIGHTS`): `admin`, `designer`, `query`, `views`, `ai`, `server`,
`analytics`, `python`, `pipelines`, `runner`. A super admin has every right and alone manages administrators.

---

## 1. Home

**What:** the landing page after sign-in, a dashboard of the person's own work on one screen (no page scrolling from
1280 × 720 up; below 900 px wide it stacks). It shows only what the account's rights allow.

- **Frontend:** `src/home/HomeApp.jsx`, `home.css`.
  - The header: the greeting, **Add your data** (a menu that asks which part the data is for) and quick actions.
  - `PARTS`: one card per part (2 × 2): a fact line, its data sources with Connect, and links.
  - The side column: `WeekChart` (runs of the last 7 days, failed ones marked), "Your last steps" (the person's own
    audit events) and "Recent work".
  - `last-part` in `localStorage` marks "Last used".
- **Backend:** `GET /api/home` (`routers/home.py`) returns one block per right the account has: counts, recent
  items, the data sources this person can see; `activity` (last 8 events, runs and failed runs per day for 7 days);
  for admins the user count and failed runs in 24 hours.
- **Tests:** `frontend/tests/browser/signin.test.mjs` (each test account sees only its parts),
  `look.test.mjs` (the bar opens without moving the page).

## 2. Navigation bar, Team chat and Ask AI

**What:** the bar on every page, with the parts, the team, the assistant, day/night, theme and the account menu.

- **`src/shared/NavBar.jsx`** with `ui/brand/navbar.css`.
  - The bar is 40 px. On hover it gets the class `wide` and shows each icon's name under it (a "label rail").
    Its height grows to 64 px with a `-24px` bottom margin, so the page below does not move.
  - The order on the right is Team chat, then Ask AI, so opening the bar moves no button
    (checked by `look.test.mjs`).
- **Panels open with `createPortal(…, document.body)`.** The bar has `perspective` for its 3D tilt, which would make a
  `position: fixed` child fixed to the bar instead of the window. That is why the Team chat and Ask AI panels live
  in `<body>`.
- **Team chat:** `TeamBar.jsx` + `routers/team.py`.
  - A heartbeat every few seconds (`POST /api/team/heartbeat`) says who is on which page.
  - Messages: `GET/POST /api/team/messages`, to everyone or to one person.
  - The heartbeat also tells a browser that the same user signed in elsewhere.
- **Ask AI:** `AskAi.jsx` + `routers/ai.py` + `backend/app/ai/`.
  - A local model (Ollama, or a server with the OpenAI-style chat API).
  - Only the tools the person's rights allow are offered (`ai/tools.py`), and each call is checked again.
  - Analytics, Pipelines, Designer and Report Server tools are in `ai/areas.py`. A `propose_*` tool changes nothing:
    it returns an action (method, path, body) that `AskAi.jsx` shows as a Yes / No card. Yes sends that request
    from the browser to the normal endpoint, where the rights are checked again.
  - Outside MCP servers are offered per right (`ai/mcp_client.py`). The service is itself an MCP server at `/mcp`.
  - Details: [ASK_AI_AND_MCP.md](ASK_AI_AND_MCP.md).
- **Shortcuts:** `src/shared/shortcuts.jsx` (the `?` list, `g` + letter, `/`), and KeyTips on the ribbons.
  Details: [LOOK_AND_SHORTCUTS.md](LOOK_AND_SHORTCUTS.md).

## 3. Data sources (data adapters)

**What:** a saved connection to a customer database or file, used by one area.

- **Kinds** (`ADAPTER_TYPES`): MongoDB, PostgreSQL, MySQL, MariaDB, SQL Server, Oracle, Snowflake, ClickHouse,
  Elasticsearch, Redis, SQLite, DuckDB, files (CSV, Excel, JSON, Parquet), Google Sheets.
- **Code:**
  - `backend/app/connectors/`: one reader per kind;
  - `routers/connections.py`: `/api/data-sources…`;
  - frontend: `src/shared/adapters.jsx` (the wizard), `SourceForm.jsx`, `ConnectionOptions.jsx` (SSH tunnel, TLS),
    `DataSourcesPanel.jsx`.
- **Read only, always:**
  - SQL runs one SELECT in a read-only transaction, with a time-out and a row limit;
  - MongoDB pipelines are parsed as data and writing stages are refused;
  - files go through DuckDB with outside file access turned off.
  - The table per kind is in ARCHITECTURE.md §3.7.
- **One area each, one owner:** a data source belongs to Designer, Query, Server or Analytics, and to the person who
  made it (`owner` in the profile). Others do not see it (404) until an admin ticks **Share with everyone**
  (`PUT /api/data-sources/{id}/share`, `shared`); only the owner or an admin may change or delete it (403). On the
  first connect the wizard asks which other parts should get a copy (`parts`; only the parts the person's rights
  allow); later, **Use in…** in the list copies it to another part. Saved adapters have **Edit** in Designer, Query
  and Analytics. The MongoDB URL field is a plain text field (no show/hide eye), and the wizard's Back / Next /
  Cancel stay visible while its middle scrolls.
- **Sensitive values:** a parameter ticked *sensitive*, or whose name says so (CNIC, IBAN, card number), is masked in
  the run log; a password, PIN or token is not written at all. A schedule that needs the real value keeps it encrypted.
  `python -m backend.app.data_check` reads the whole system database and names what looks wrong, without showing a value.
- **Secrets:** they are kept encrypted (`REPORTING_SECRETS_KEY`) in the secrets table. A page only ever sees
  "URL saved".
- **More kinds:** [MORE_DATA_SOURCES.md](MORE_DATA_SOURCES.md). **Several sources in one place:**
  [MULTI_SOURCE.md](MULTI_SOURCE.md).

## 4. Query

**What:** a read-only workspace to browse a data source and try queries.

- **Frontend:** `src/query/QueryApp.jsx` (tabs, typed filters, the result grid and document view),
  `src/shared/SavedQueries.jsx`.
  - Only data sources that were opened are listed (Open, Disconnect, Disconnect all).
  - Changed tabs ask before closing.
- **Backend:** `routers/query_workspace.py`:
  - `/api/query/mongo/collections | find | aggregate | fields`;
  - `/api/query/sql/schema | run`;
  - saved queries in `saved_queries.py`.
- **Join across sources:** Query can join datasets of two data sources through the Analytics model
  (`analytics/engine.py`).
- **Create view** (right `views`): `CREATE VIEW` on SQL or `db.createView` on MongoDB, in the customer's database,
  after a confirm step. This is the only action that creates anything there.

## 5. Designer

**What:** a band-based report designer. Its output is a report definition that the engine fills with data and draws
as PDF, Excel or CSV.

- **Frontend** (`frontend/src/`):
  - `App.jsx`: layout; tabs Setup / Design / Source / Preview;
  - `Ribbon.jsx`: the ribbon, with KeyTips;
  - `store.js`: state and undo;
  - `designModel.js`: pure design functions;
  - `Canvas.jsx`, `Properties.jsx`, `SetupForm.jsx`, `TableEditor.jsx`, `Preview.jsx`.
- **Backend:**
  - `routers/designer.py` and `workspace.py` (drafts, `/api/admin/workspace…`, `/api/admin/drafts…`);
  - `repository.py` (publish into folders);
  - `report_layouts.py` (the layout gallery and team layouts);
  - `importers/` (`.jrxml` in) and `exporters/jrxml_export.py` (`.jrxml` out). In a MongoDB query `$P!{X}` may stand where
    a whole stage (or a `$switch` branch) stands when `X` is a computed parameter: its text becomes none, one or several
    stages, checked like any other stage. What a reader types for it may hold only plain text (`SAFE_TYPED`).
- **Report engine** (`backend/app/rendering/`):
  - the fill engine walks the bands over the query rows;
  - `pdf.py` draws the PDF, with right-to-left and text shaping (`rtl.py`, `shaping.py`);
  - Excel and CSV writers;
  - expressions in `backend/app/expressions/`.
- **Setup order:** Report details · Parameters · Data & query (the data adapter, then the query language, the
  collection and the query in one part; the collection field hides when a Mongo Shell query names its collection) ·
  Fields (read from the query **and** from a sample of the data, so fields outside `$project` / `$group` are found) ·
  Layout.
- **Date parameters:** a start date means 00:00:00; an end date (`$lte`) means 23:59:59, or now when it is today
  (`queries/mongo_query.py` `DayValue`, `_date_boundary`). **Include the whole end day** (`includeEndDay: false`
  turns it off) makes the range stop at 00:00 of the end day. The end date may not be before the start date (the
  same day is fine); the run forms limit the date pickers the same way (`relativeDates.js` `dateRange`). SQL
  drivers get a plain `date`.
- **Panels and keys:** the side panels are resized by dragging their edge grip (or focus it and use ← →); the Dataset
  and Query dialog and the Layouts gallery close with Esc; the gallery's ← → / Enter / `/` work wherever the focus is.
  **Full screen** (`shared/FullScreen.jsx`, also in Query and Analytics): a button at the bottom right hides the bar,
  shows "Press Esc to exit full screen" and Esc leaves it.
- **Data in a report:**
  - the main data source and query;
  - parameters `$P{…}`, bound by the driver, never pasted into the SQL;
  - other data sources joined in from Setup, whose fields become report fields.

## 6. Analytics

**What:** datasets, a model that relates them, and interactive dashboards.

### 6.1 Datasets and the model

- A **dataset** is a query result imported into Parquet files and read with DuckDB (`analytics/store.py`,
  `analytics/refresher.py`).
  - Its columns have a kind: `number`, `text`, `date` or `bool`.
  - Tables: `rs_analytics_datasets` and `rs_analytics_refreshes`.
- The **model** (`rs_analytics_relationships`, `analytics/model.py`) says dataset A's column equals dataset B's
  column.
  - The engine joins along the shortest path (LEFT JOIN).
  - So one visual can combine, for example, a MongoDB dataset with a SQL Server one.
  - Editor: the Relation editor in Analytics → Model.

### 6.2 The query engine

`analytics/engine.py` turns a visual into DuckDB SQL:

- **Input:** the fields to group by, the values to summarise, and the filters.
- **Safety:** names are checked against the dataset's columns and quoted. Every value is a bound parameter, cast to
  the column's type.
- **Limits:** memory, threads, a time-out and a row limit per query.
- **Filter operators:** `in`, `not_in`, `eq`, `ne`, `gt`, `gte`, `lt`, `lte`, `between`, `contains`, `starts`,
  `is_null`, `not_null`.
- **Not reachable:** a filter on a dataset the visual cannot reach through the model is ignored. The dashboard says
  why.
- **Own filter skipped:** a filter whose `fromTile` is the visual's own id is not applied to that visual. That is how
  a clicked bar keeps showing every bar.

API:
- `POST /api/analytics/query-batch`: every visual of a dashboard in one request.
- On the Server, the viewer route `/api/server/dashboards/{id}/query-batch` allows only the datasets that dashboard
  uses.

### 6.3 Dashboards

**Saved:** `rs_analytics_dashboards` (tiles and dashboard filters, as JSON).

**Frontend** (`src/analytics/`):
- `Dashboard.jsx`: the grid, editing, and all the filtering state;
- `Visual.jsx`: the visuals, drawn with ECharts (chart, table, slicer, map, card);
- `VisualEditor.jsx`: the edit pane, in three tabs: **Build** (the visual types, the dataset, the field wells,
  filters on the visual, drill-through and links, the field list), **Format** (numbers, order, labels and the
  visual's own look) and **Theme**;
- `DashTheme.jsx`: the dashboard's own theme (series colours, text, visuals, page, Filters pane, filter cards),
  saved as `theme` with the dashboard and checked by `analytics/store.py` `clean_theme`; a visual's own look still
  wins. The 🎨 Theme button in the Add bar opens it without choosing a visual. The contents panel on the left can
  be resized or hidden (‹ / ›);
- `FilterPane.jsx`: the Filters pane;
- `analytics.css`.

**The filters each visual gets** (one `useMemo` in `Dashboard.jsx`, sent with `queryBatch(queries, filters)`):

| Source | Made from | Kept |
|---|---|---|
| Dashboard filters | the dashboard's saved filters | with the dashboard |
| Slicers | the values chosen in a slicer tile | in the page |
| Click (cross-filter) | `picks[tileId]` → `in [value]`, `fromTile` = that tile | in the page |
| Hover | `hover = {tile, value}` → `in [value]`, `fromTile` = that tile, `hover: true` | in the page |
| Drill | the drill path of a visual | in the page |
| Filters pane | `paneFilters(items)` | `localStorage` `dash-pane-<dashboardId>`, per browser |

**Hover filter:**
- `Visual.jsx` reports the category under the mouse:
  - ECharts `mouseover` / `mouseout` / `globalout`;
  - table rows `mouseenter` / `mouseleave`;
  - map regions.
- `Dashboard.jsx` debounces it: 140 ms before it filters, 260 ms before it clears. Moving across bars does not send a
  request per bar.
- A click wins over a hover on the same visual.
- Hover filters make no filter chip, so the page never jumps.
- It can be turned off: `localStorage` `dash-hover-filter = off`.
- **Answer cache:** a `Map` of `JSON.stringify([queries, filters])` → results.
  - It keeps up to 40 entries, each for 60 s.
  - Moving back over a bar is answered from it at once.
  - Reload (button, `Ctrl+Enter`, ribbon) always asks again.

**Filters pane** (`FilterPane.jsx`): each item is
`{dataset, column, kind, mode: list|range|text, values, exclude, min, max, op, text}`.
- `paneFilters()` turns an item into one engine filter:
  - list mode → `in` / `not_in`;
  - range mode → `between` / `gte` / `lte`, numbers cast to numbers;
  - text mode → `contains` / `starts` / `eq` / `ne`.
- The list mode reads the column's distinct values through a slicer query. That query is filtered by every *other*
  filter, so the list shows only values still possible.

**Look of a visual:**
- Saved in `tile.options.style`: `{shadow 0–4 (none: the theme's), shadowColor, radius 0–28, rotate −180–180, background
  'none' | '#rrggbb', border: false, locked, hideOnPhone}`.
- The backend keeps `options` as given, so no backend change is needed for a new look option.
- `tileLook(style)` makes the inline style:
  - `box-shadow` from the `SHADOW` table and `--sh` (the shadow colour);
  - `--tile-radius` with the class `own-radius`;
  - `--tile-rotate` with the class `turned`.
- Why CSS variables: the theme's `pixelfx.css` forces the tile radius with `!important`, and the tiles' entry
  animation holds `transform`. So the corners use a more specific `!important` rule, and the turn uses the separate
  `rotate` property.
- `locked` removes drag and resize. `hideOnPhone` hides the visual at ≤ 820 px.

**Screen sizes** (`analytics.css`):

| Width | Layout |
|---|---|
| over 1100 px | the saved 12-column layout; the Filters pane is a 290 px column |
| 821–1100 px | visuals span 6 columns (two per row, `grid-auto-flow: row dense`); `tile-wide` (width ≥ 7) takes the row; the pane stacks above |
| up to 820 px | one visual per row; `turned` visuals stand straight; `phone-hide` visuals are hidden |

### 6.4 The rest of Analytics

- **Maps.**
- **ML lab** (`analytics/ml.py`).
- **Python scripts** (`pyscript.py`, sandboxed in `pysandbox.py`; right `python`). `REPORTING_PYTHON_RUNNER` = `process` (default: own process, audit hooks, Windows job object of one process / Linux rlimits), `docker`, `bwrap` (namespaces, only the work folder writable, empty environment) or `off`; `pyscript.isolation()` is shown in `/api/analytics/info`.
- **Charts** load lazily: `analytics/echartsLoader.js` imports `echartsSetup.js` on the first chart and `echartsMaps.js` only when `needsMaps(option)`.
- **Pipelines** (`pipeline.py`; right `pipelines`).
- **Embedding** (`routers/embed.py`, `ui/embed/`).
- **Demo data** (`samples.py`): four sample dashboards and six datasets with synthetic rows, flagged `sample`.
  They stay in Analytics: `report_source.readable()` leaves them out of the Analytics model (Query, Designer,
  report runs), `/api/server/repository` and the ZIP export leave out the sample dashboards and the *Samples* folder
  while only they are in it, and `/api/home` neither counts them nor lists them. The Designer never makes up rows:
  a preview without data has no rows, and a table's own dataset without a data adapter is empty.
- **Files:**
  - `.mdash` bundles in and out (`bundle.py`);
  - `.pbit` / `.pbix` dashboard import (`importer.py`, `powerbi.py`);
  - samples (`samples.py`).

## 7. Server

**What:** the report server. It holds the published reports and dashboards in folders, and runs, schedules,
versions and shares them.

- **Frontend:** `src/server/ServerApp.jsx`: folders, reports, dashboards, the resource panel, schedules, uploads and
  permissions.
- **Backend:**
  - `routers/server_portal.py` (`/api/server/…`): the repository, runs, versions, dashboards;
  - `routers/jobs.py` and `backend/app/jobs/`: the scheduler (`schedule.py`, `runner.py`), e-mail (`mailer.py`) and
    other delivery targets (`delivery.py`);
  - `routers/deliveries.py`.
- **Access:**
  - the right `server`, then the **folder permissions** (viewer / designer / admin per folder);
  - API keys reach only their own folders;
  - `/generate/{ID}.{pdf,xlsx,csv}` serves signed links and API keys;
  - `/ui` is the runner for the `runner` right.
- **Runs:** each run is logged in `rs_report_runs`; every change is logged in the audit trail `rs_audit_events`
  (append-only, hash chain).

## 8. Admin

**What:** the administration pages. One tab per file in `src/admin/`.

| Tab | Backend | Notes |
|---|---|---|
| Overview | `monitoring.py` | health and counts |
| Account requests | `users.py` (`/api/server/account-requests`, `/api/admin/account-requests`) | "Request an account" on the sign-in page: name, username, e-mail, phone, parts, note, password (kept only as a salted hash); a one-time form token (not sent in under 4 s), a hidden field for bots, 3 per computer in 10 minutes and 10 a day, 30 an hour for everyone, 200 waiting at most, the same e-mail or username kept once; the same answer whether or not a name is taken; an admin approves (parts can be changed) or rejects with a reason in Admin → Users → Requests; `REPORTING_ACCOUNT_REQUESTS=off` turns it off |
| Users & rights | `users.py`, `accounts.py` | bulk add from pasted cells; passwords PBKDF2-SHA256 (600 000 iterations); a lock after failed sign-ins |
| Forgotten passwords | `accounts.py`, `security/recovery.py` | 6-digit e-mailed code (`REPORTING_RESET_CODE_MINUTES`, 5 wrong tries) or an approved link; super admins: 10 one-time recovery codes (hashes in `recovery_codes`) or `reset_password`; every new password goes through `recovery.change_password` (none of the last 5, `password_history`, an e-mail to the owner); every request is e-mailed to the administrators (one per account every 10 minutes); against bots (`security/form_guard.py`): a one-time form token (not sent in under 2 s), a hidden field, 5 per computer in 10 minutes and 20 a day, 60 an hour for everyone, one request per account every 2 minutes and 5 a day |
| Rate limits | `security/rate_store.py` | memory or Redis (`REPORTING_RATE_STORE`; time from `redis.call('TIME')`); store down: `REPORTING_RATE_STORE_DOWN=local` (each instance takes `ceil(limit / REPORTING_INSTANCES)`) or `closed` (429, retry after 30 s); `status()` feeds the `rate_store_down` alert |
| API keys | `api_keys.py` (`/api/admin/api-keys`; own keys at `/api/account/api-keys`) | owner, scopes, folders, addresses, expiry e-mail, rate limit, daily quota (`rate_store.day_hit`), rotation with grace, usage |
| Automations | `automations.py` (route + `backend/app/automations.py`) | signed webhooks per event; [AUTOMATIONS.md](AUTOMATIONS.md) |
| Flows | `flows.py` | trigger + up to 20 steps; [FLOWS.md](FLOWS.md) |
| API & Postman | `public_api.py` | `postman/` collection |
| AI & MCP | `ai.py`, `backend/app/ai/` | the model for Ask AI and the outside MCP servers per right; [ASK_AI_AND_MCP.md](ASK_AI_AND_MCP.md) |
| Data sources | `connections.py` | every area's data sources |
| Analytics | `analytics.py` | storage and limits |
| Deployment record | `deploy_record.py`, `routers/deploy_record.py` (`/api/admin/deploy-record`, `…/notes`, `…/download?format=md|pdf`; super admin or admin token) | built from the running service; secrets as set + PBKDF2 fingerprint; notes in `settings/deploy_notes.json`; `note_start()` in the lifespan writes `deploy_starts` (last 200) and feeds the `secret_changed` alert |
| Page styles | `ui_style.py`, `routers/server_portal.py` (`PUT /api/server/me/style`), `routers/admin_tools.py` (`PUT /api/admin/ui-style`, any admin) | PixelFX, Studio, Bold; each user's choice in `user_settings` (`settingName` = style, removed with the user) and in localStorage `reporting-style`; the default for everyone in `settings/ui-style.json`, handed out by `/api/branding` (sign-in page, embedded viewers too); CSS in `frontend/src/shared/ui-styles.css` (tokens per style, day and night) |
| Capacity | `cluster.py`, `routers/cluster_capacity.py` (`/api/admin/cluster?people=n`) | heartbeats in `service_instances` (`REPORTING_HEARTBEAT_SECONDS`); `REPORTING_ROLE` all / web / worker; `lease()` (atomic `insert` in every backend) for the scheduler; shared folder check by marker files in `<exports>/.instances`; the plan (≈75 people per web instance); alerts `queue_backlog`, `instance_gone` |
| System database | `system.py`, `backend/app/db/` | backups and restore (`db/recovery.py`) |
| Limits, Monitoring, Logs | `admin_tools.py`, `monitoring.py`, `server_logs.py` | |
| Name & look | `branding.py` | product name, logo, colours |

**Several instances (scale).** Background runs wait in `work_queue` (system database); a worker takes one by deleting
its row (only one delete succeeds), marks it in `work_running`, and `JobRunner.recover()` fails runs whose instance
stopped. Parameter values are sealed with `REPORTING_SECRETS_KEY` (Fernet); without it, runs with sensitive values stay
in the memory of the instance that queued them. "Deliver later" tickets are rows of `delivery_tickets`; their files
are in `REPORTING_EXPORT_DIR` (written as `.part`, then renamed). Years of data: `slices.py` (a report's
`exportSlices`: a big background export reads its date range a month / week / day / year at a time) and incremental
dataset refresh (`analytics/importer.py`: `$P{since}` from the largest imported value, merged by key with DuckDB).
Schema step 15 adds these tables. Load test across instances: `tools/load_test.py --base A,B --jobs|--later`.

Security of the whole: [SECURITY_TESTING.md](SECURITY_TESTING.md) and ARCHITECTURE.md §3.9.

## 9. Tests

| What | Where | Run |
|---|---|---|
| Backend | `tests/` | `python -m pytest -q` (with `REPORTING_SKIP_ENV_FILE=1`, `REPORTING_STORAGE=files`; `MONGO_TEST_URL`, `MSSQL_TEST_URL`, `MYSQL_TEST_URL`, `PG_TEST_URL` and `ORACLE_TEST_URL` add the tests of each system database) |
| Lint | | `ruff check .` |
| Browser | `frontend/tests/browser/*.test.mjs` | `npm run test:browser` (starts its own service on a scratch data folder) |

Manual steps: [../TESTING.md](../TESTING.md). Design checks: [design-testing/](design-testing/).
