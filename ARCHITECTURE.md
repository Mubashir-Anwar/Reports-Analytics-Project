# Architecture — Analysis

**Analysis** (the default product name; Admin → Name & look renames it) is a reporting and analytics product:
- a band-based report designer,
- a report server,
- self-service dashboards,
- automations and flows.

It is written in **Python (FastAPI)** and **React**, and it runs as **one service** that serves both the API and the
web pages.

This document has three parts:
1. **The picture**: what the parts are and how a request moves through them.
2. **The rules**: where new code goes, so the structure stays simple.
3. **The details**: one section per area, for when you work on it.

Keep it true: when the structure changes, change this file in the same pull request.

---

## Part 1 — The picture

### 1.1 One service, five layers

```mermaid
flowchart TB
  subgraph Browser["Browser (React pages, one build in ui/app)"]
    P["/home · /designer · /query · /server · /analytics · /admin · /login"]
  end
  O["Other systems<br/>websites, n8n, Zapier"]
  subgraph Service["The service (one Python process)"]
    R["1 · Routers<br/>backend/app/routers — HTTP in, checks who is calling"]
    S["2 · Services<br/>backend/app/services — shared work, take ctx first"]
    E["3 · Engines<br/>rendering · expressions · queries · analytics · importers"]
    C["4 · Cross-cutting<br/>events · background · security/outbound · jobs"]
    D["5 · Storage and data sources<br/>db · storage · connectors"]
  end
  P -->|"/api/… (sign-in cookie)"| R
  O -->|"/api/v1/… (API key) · /generate"| R
  R --> S --> E
  R --> C
  S --> C
  S --> D
  E --> D
  C -->|"signed webhooks, e-mail, SFTP"| O
  D --> DB[("System database<br/>files · SQL · MongoDB")]
  D --> SRC[("Data sources<br/>MongoDB · SQL · files · …<br/>read-only")]
```

**A layer only calls the layers below it.** Routers call services; services call engines, cross-cutting parts and
storage; engines never import routers or services. A lower layer that needs to tell a higher one something
*publishes an event* (§1.3) and does not call it.

### 1.2 How a report run moves through the layers

```mermaid
sequenceDiagram
  participant B as Browser / API key
  participant R as routers/generate.py or server_portal.py
  participant S as services/runs.py
  participant Q as queries + connectors
  participant E as rendering/engine
  participant L as services/records.py
  participant V as events.py
  B->>R: run report X with parameters
  R->>R: who is calling? right, folder, rate limit
  R->>S: run_report_rows(definition, values)
  S->>Q: build the read-only query, values bound
  Q-->>S: records (row and time limits)
  S->>E: fill and draw the design (PDF / Excel / CSV)
  E-->>R: the file
  R->>L: log_run (run log, audit trail, monitoring)
  L->>V: publish report.run.succeeded
  V-->>V: automations and flows queue their work in the background
  R-->>B: the file
```

### 1.3 Things that happen later: events and background work

These parts are new in Round 4 and make the rest simpler:

| Part | File | What it does |
|---|---|---|
| **Events** | `backend/app/events.py` | `publish("report.published", data)` where something happens. Listeners subscribe by name: today **automations** and **flows**. A failing listener never breaks the action or the other listeners. |
| **Background work** | `backend/app/background.py` | Named pools of worker threads: `automations` (3 workers, ≤ 1000 waiting), `flows` (2, ≤ 20) and `webhooks` (2, ≤ 200). A full pool turns work away and counts it. Admin → Monitoring shows every pool. When the app stops, waiting work is dropped. |
| **Outgoing calls** | `backend/app/security/outbound.py` | Every HTTP call to an address a person typed (webhooks, automations, flows, deliveries, ClickHouse and Elasticsearch, the alert webhook). It never calls cloud metadata, never follows redirects and always has a time-out. Internal addresses are allowed only with `REPORTING_WEBHOOK_ALLOW_PRIVATE=true`. |

```mermaid
flowchart LR
  A["records.log_run<br/>workspace publish<br/>runner delivery failed<br/>monitoring alert"] -->|"events.publish"| EV(("events"))
  EV --> AU["automations.emit"] -->|"background.submit('automations')"| W1["signed webhook<br/>(outbound.open_url)"]
  EV --> FL["flows.on_event"] -->|"background.submit('flows')"| W2["flow run: report → check → e-mail → webhook"]
```

Report jobs, Analytics refreshes and file deliveries keep their own worker pools. They are long work, sized by their
own settings (`REPORTING_JOB_WORKERS`, Analytics refresh workers, delivery workers).

---

## Part 2 — The rules (where does new code go?)

| You are adding … | Put it in … | Remember |
|---|---|---|
| a new endpoint | the router of its area, `backend/app/routers/<area>.py` (`register(app, ctx)`) | check the caller first: `require_admin(request, …)`, a session, or an API key. `tests/test_regression_access.py` fails for a route that answers strangers |
| work two routers share | a `backend/app/services/<topic>.py` function with `ctx` as its first parameter, listed in `__all__` | `bind_services(ctx)` puts it on `ctx` |
| "when X happens, also do Y" | an **event**: `events.publish(...)` at X, a listener with `events.subscribe("y", handler)` for Y | never call the other feature directly; add the event to `events.EVENTS` if users may choose it |
| work that may take long or may fail | `background.submit("<pool>", fn, *args)`; add the pool to `background.POOLS` | `None` means the pool is full: log it and tell the user |
| an HTTP call to a URL a person typed | `outbound.check_url(url)` when it is saved, `outbound.open_url(request, timeout)` when it is called | never `urllib.request.urlopen` directly |
| a new kind of stored record | an `Entity` in `backend/app/db/entities.py`, added to `ENTITIES` | the same record works on files, SQL and MongoDB (§6) |
| a secret (password, signing key) | `security/secrets.py` (an owner type), never in a record or a log | encrypted when `REPORTING_SECRETS_KEY` is set |
| design / report output | the topic file under `backend/app/rendering/` (§3.2) | import from `rendering.engine`, which names everything |
| a page or tab | `frontend/src/<page>/`; the Admin tabs are in `frontend/src/admin/AdminApp.jsx` (`TABS`, `TAB_LOOK`) | `npm run build` and commit `ui/app` |

**Always**
- `ruff check .` and `pytest` pass (CI runs both, plus the browser tests and a Docker build).
- Report data is only ever **read**: queries are parsed as data and run read-only, and expressions are
  interpreted, never executed.
- Values of report parameters never go into logs, events or webhooks (sensitive ones are masked in the run log).
- To replace a function in a test, patch it where it is defined.

---

## Part 3 — The details

### 3.1 Repository layout

```text
backend/app/               the service; start: uvicorn backend.app.main:app
  main.py · factory.py     the ASGI app; make_app(): context, middleware, every router
  context.py               create_context(): settings, data folder, start-up / shut-down (lifespan), ctx
  routers/                 HTTP, one module per area (list in §3.4)
  services/                shared work (guards, runs, repository, records, access, connections, …)
  events.py                internal events (publish / subscribe)
  background.py            background worker pools
  automations.py           signed webhooks to other tools (Admin → Automations)
  flows.py                 trigger → steps, run history (Admin → Flows)
  monitoring.py            metrics, alert rules, notifications (Admin → Monitoring, /metrics)
  rendering/               the report engine (§3.2)
  expressions/jexpr.py     the safe interpreter of report expressions
  queries/                 mongo_query.py, sql_query.py: queries parsed as data, read-only checks, $P{} bound
  connectors/              MongoDB, SQL, more sources (files, sheets, Redis, ClickHouse, …), SSH tunnels
  analytics/               datasets (Parquet + DuckDB), dashboards, visual queries, refresher, ML, pipelines
  importers/ · exporters/  .jrxml in / out, dashboard file import, the list of what an import converts
  jobs/                    schedules, report jobs (runner.py), deliveries (e-mail, SFTP, API, folder)
  db/                      the system database: typed records and entities on files, SQL or MongoDB
  storage/                 the document store (reports, drafts, files) on the same backends
  security/                users and sessions, API keys, permissions, secrets, headers, webhooks, outbound
frontend/                  React (Vite); pages: index (designer), server, admin, analytics, query, home, login
  src/ (designer) · src/server · src/admin · src/analytics · src/query · src/home · src/portal · src/shared
ui/                        what the service serves: app/ (built pages), the plain-JS runner, embed/, brand/
tests/                     pytest; frontend/tests/browser/ the browser tests (Chrome over DevTools)
docs/                      per-feature guides (SETTINGS, AUTOMATIONS, FLOWS, SECURITY_TESTING, …)
deploy/ · Dockerfile       docker-compose (PostgreSQL + 2 instances + nginx), the image (no data inside)
postman/ · tools/          the API collection, demo data, performance baselines
data/                      runtime data: never in git or in the image
```

### 3.2 The report engine (`backend/app/rendering/`)

A design is plain JSON. Nothing in it is ever executed. The engine is split by topic, and the rest of the service
imports everything from `rendering.engine`:

| File | What it holds |
|---|---|
| `engine.py` | the one name to import from: it names every part below (`from backend.app.rendering import engine`) |
| `design_spec.py` | what a design may contain: band keys, element and dataset kinds, limits, fonts |
| `markup.py` | rich text (HTML / styled) → a PDF paragraph or plain text |
| `values.py` | `$F/$P/$V` tokens, `{= … }` formulas (AST-checked arithmetic only), number and date patterns, sample records |
| `validate.py` | `validate_design()`: the only gate for a design (every element, band, dataset, join, hyperlink rebuilt from an allow-list) |
| `pdf.py` | `_Render`, the fill engine, and `render_design_pdf` |
| `tables.py` | CSV / Excel: one row per record (tabular), cell for cell like the PDF (grid), or both (mixed); formulas neutralised |
| `outputs.py` | `render_report_output()`: a band design or a simple table, the one path for `/generate`, `/server` and Run |
| `rtl.py` · `shaping.py` | Urdu / Arabic: line order and letter joining (HarfBuzz when installed) |
| `spool.py` | very large CSV / Excel written to disk while the records are read |

The fill engine (`_Render`) works in this order:
1. Records → calculated fields → the dataset filter → sort → groups.
2. Variables (Sum / Count / Average / Min / Max / First, reset per report or group).
3. Bands in the usual order: Background, Title, Page Header, Column Header, group headers, Detail, group footers,
   Column Footer, Page / Last Page Footer, Summary, No Data. A section may have several bands, each with its own
   *Print When*.
4. Stretch, *Print When* and *Evaluation Time*. It makes two passes, so "Page X of Y" and report totals are right.
5. Table, Crosstab, List and Subreport expand into rows, break across pages and repeat their header.

Expressions (`expressions/jexpr.py`) are a small tokenizer, parser and evaluator for the Java-like expressions of
`.jrxml` reports: methods of `String`, `Date` and `Math`, ternaries, number and date formats. It never calls
Python `eval`, and unknown methods are errors.

### 3.3 Start-up, requests and shut-down

- **Start:** `make_app()` calls `create_context()` once. It reads the settings, prepares the data folder, logging
  and the system database (upgrades take a backup first, see `db/recovery.py`), and loads the published reports
  into `reports_by_id`.
- **Shared helpers:** `bind_services(ctx)` puts every `services/` function on `ctx`. Each router's
  `register(app, ctx)` takes what it needs and adds its endpoints.
- **Lifespan (`context.py`):**
  - on start: `flows.recover()` (marks flow runs that a restart cut off), the Analytics
    recovery, the job runner (scheduler loop: schedules, dataset refreshes, schedule flows) and the monitor;
  - on stop: the same in reverse, with `background.shutdown()` first (waiting work is dropped; a new app in the same process gets fresh pools).
- **Requests:** handlers run in worker threads (`offload.ThreadedRoute`, `REPORTING_WORKER_THREADS`). Nothing slow
  runs on the event loop.
- **Several instances:**
  - They share one system database; each reloads its report list when the repository revision changes.
  - Turn the scheduler on in one instance only (`REPORTING_SCHEDULER=off` in the others).
  - Events and background pools are per instance: an event is handled where it happened.

### 3.4 HTTP API (routers)

| Area | Paths | Who may call |
|---|---|---|
| Pages | `/`, `/login`, `/home`, `/designer`, `/query`, `/server`, `/analytics`, `/admin`, `/ui` | signed in; each page needs its right |
| Report access | `/generate/{ID}.{pdf,xlsx,csv}`, `/reports` | signed link, API key or admin token |
| Public API v1 | `/api/v1/reports…`, `/api/v1/jobs…`, `/api/v1/analytics…`, `/api/v1/flows/{id}/trigger`, `/api/v1/openapi.json` | API key (its folders, addresses, rate limit) |
| Designer | `/api/admin/workspace…`, `/api/admin/drafts…`, `/api/admin/designer/…`, `/api/admin/jrxml/…`, fonts, patterns, layouts | Designer right |
| Repository | `/api/admin/reports…`, `/api/admin/folders…` | Designer (save), Admin (delete) |
| Data sources | `/api/data-sources…` (older: `/api/admin/connections…`) | the right of their area; Admin: all |
| Query | `/api/query/…`, saved queries | Query right |
| Report Server | `/api/server/…` (repository, runs, schedules, versions, dashboards) | Report Server right; folder permissions |
| Analytics | `/api/analytics/…` | Analytics right |
| Administration | `/api/admin/users…`, `api-keys`, `automations`, `flows`, `monitoring`, `logs`, `limits`, system database, branding | Admin right |
| Health | `/health`, `/ready` (status only), `/metrics` (Prometheus, `REPORTING_METRICS_TOKEN`) | open / metrics token |

### 3.5 Frontend

One Vite build (`cd frontend && npm run build` → `ui/app/`) with several pages. They share:
- `portal/Shell.jsx`: the page frame, notices and dates;
- `shared/`: the NavBar with day/night, themes, folders, data-source forms, the team bar, shortcuts and the
  page styles: Unikrew, PixelFX, Studio and Bold (`ui-styles.css`, `StyleMenu.jsx`; `html[data-style]` from `ui/brand/theme.js`);
- `api.js`: the fetch helper (sign-in cookie).

| Page | Folder | Main files |
|---|---|---|
| Designer | `src/` | `App.jsx` (layout, tabs Setup / Design / Source / Preview), `Ribbon.jsx`, `store.js` (state, undo), `designModel.js` (pure design functions), `Canvas.jsx`, `Properties.jsx`, `SetupForm.jsx`, `TableEditor.jsx`, `Preview.jsx` |
| Report Server | `src/server/` | `ServerApp.jsx` (folders, reports, dashboards), resource panel, schedules, uploads, permissions |
| Query | `src/query/` | `QueryApp.jsx`, typed filters, result grid and document views |
| Analytics | `src/analytics/` | datasets, model, dashboards (12-column grid, cross-filters), visuals (ECharts), ML |
| Admin | `src/admin/` | one tab per file: Overview, Users & rights, API keys, Automations, Flows, API & Postman, Data sources, Analytics, System database, Limits, Monitoring, Name & look, Logs |
| Home | `src/home/` | what each right offers, recent work |

### 3.6 Storage (`REPORTING_STORAGE`: `files`, `sql`, `mongodb` or `postgresql`)

There are two layers, both on the backend the customer already has:

- **Document store** (`storage/store.py`, `get_store()`): key → JSON document, file, folder or log line.
  `storage/routed.py` sends reports, drafts, folders and data sources to real tables on SQL and MongoDB.
- **System database** (`db/`): typed records with the same fields everywhere.
  - The run log `rs_report_runs` and the audit trail `rs_audit_events` (append-only, hash chain).
  - Entities: users and rights, API keys, permissions, versions, history, schedules, runs, Analytics, secrets,
    automations and their deliveries, flows and flow runs.

Rules that keep the backends interchangeable:
- The app makes the ids (time-ordered) and the timestamps (UTC, milliseconds).
- No stored procedures, triggers or vendor-only types.
- One write touches one row or document.
- `tests/test_system_db.py` runs the same tests on files, SQLite, MongoDB, PostgreSQL, MySQL, SQL Server and Oracle.

Upgrades: `db/recovery.py` takes a backup `.zip` before a new version or schema step, and logs every step in
`rs_upgrade_log`. Commands: `python -m backend.app.db.recovery status | backup | list | verify | restore`.

### 3.7 Data sources (read-only, always)

| Kind | How it is read | Why nothing can change |
|---|---|---|
| MongoDB | aggregation pipelines parsed as data | `$out`, `$merge`, `$where`, `$function` and system collections are refused |
| PostgreSQL, MySQL / MariaDB, SQL Server, Oracle, Snowflake | one SELECT, `$P{}` bound by the driver | read-only transaction (SQL Server: rolled back), statement time-out, row limit |
| ClickHouse, Elasticsearch | their HTTP SQL APIs, through `outbound.open_url` | `readonly=2` / read by nature; no metadata address, no redirects |
| Redis | SCAN and read commands only | nothing is written |
| SQLite, DuckDB, files (CSV, Excel, JSON, Parquet), Google Sheets | DuckDB in-process | `enable_external_access = false`: a query cannot read other files of the server |

Each data source belongs to one area (Designer, Query, Report Server, Analytics). Its secrets stay in the secrets
table and pages show "URL saved", never the URL. The SSH tunnel and TLS options apply only where a connection opens.

### 3.8 Automations and flows

- **Automations** (`automations.py`, Admin → Automations): an event → a signed webhook to n8n, Zapier, Make or an
  own server. Each automation has its own secret, events, folders and delivery log. Guide: `docs/AUTOMATIONS.md`.
- **Flows** (`flows.py`, Admin → Flows):
  - A trigger: by hand, a schedule, an event, or another tool with an API key.
  - Up to 20 steps: run a report, check a value, send an e-mail, call a signed webhook.
  - Values are filled by `{{look-ups}}` only.
  - Reports run as the administrator who saved the flow. When an API key starts it, only reports in that key's
    folders run.
  - Flow-run reports do not start event flows again.
  - Guide: `docs/FLOWS.md`.

### 3.9 Security model (details: DEPLOYMENT.md, docs/SECURITY_TESTING.md)

- **Who calls:**
  - People sign in with named accounts and rights (Admin, Designer, Query, Report Server, Analytics, Run reports;
    super admins).
  - Systems use API keys (folders, addresses, expiry, rate limit).
  - The admin token is for automation and first setup only.
- **Sign-in:** sessions are HMAC-signed `HttpOnly`, `SameSite=Strict` cookies, revoked on sign-out and password
  change. Failed sign-ins lock the account and the computer for a while.
- **Every response:** CSP (the site's own scripts only), `X-Frame-Options`, `nosniff`, `Referrer-Policy`.
  Embeds allow framing only by the key's origins.
- **Areas:** each can be switched off per instance; admin pages can be limited to IP ranges.
- **Outgoing calls:** through `security/outbound.py` (§1.3).
- **Secrets:** they never leave the server and never enter git. They are encrypted at rest with
  `REPORTING_SECRETS_KEY`.

### 3.10 Main flows

1. **Design:**
   - Setup: name → ID, data source, query, *Read fields*.
   - Then choose a layout, or design freely.
   - **Save** writes only the workspace.
2. **Preview:** the draft's query runs (first records), then the design is drawn as a PDF in the viewer.
3. **Publish:**
   - The draft is validated and copied to the server folder, and `reports_by_id` is updated.
   - It is recorded in the history, and the event `report.published` is published.
4. **Run** (`/server`, `/generate`, API, schedule, flow):
   - Parameters are checked, then the query runs read-only with the values bound.
   - `render_report_output` makes the file.
   - The run is logged, and the event `report.run.*` is published.
5. **Subreport:** while filling, its parameter expressions are evaluated. The published subreport runs its own query
   (cached per parameter set, at most 200 runs) and is drawn in place.

### 3.11 Not built yet

- List and Chart elements on a sub-dataset; column groups in the Table editor.
- Events and background pools shared across instances (today each instance handles its own). This belongs to the
  scale topic, still open.
