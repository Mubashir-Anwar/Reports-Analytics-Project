# Architecture — Analysis

**Analysis** (default product name; Admin → Branding renames it) is a reporting and analytics product: a band-based report designer, a report server and
self-service dashboards, written in **Python (FastAPI)** and **React**. Designers
build band-based reports in the browser, save them in their own workspace, publish them to a server repository,
and users or other systems run them as PDF, Excel or CSV. Analytics imports query results into Parquet datasets
and shows them on dashboards.

This document explains **what every part is, why it exists and how the parts work together**, for the backend
and frontend teams. Keep it up to date when the structure changes.

---

## 1. The big picture

```mermaid
flowchart LR
  subgraph Browser
    D["/designer<br/>Report Designer (React)"]
    S["/server<br/>Report Server portal (React)"]
    A["/admin<br/>Administration (React)"]
    U["/ui<br/>Report runner (static JS)"]
    B["/analytics<br/>Datasets and dashboards (React)"]
  end
  W["Website / Java server"] -->|"/generate/ID.pdf<br/>signed link or X-Report-Token"| API
  D -->|"/api/admin/* (login cookie)"| API
  A -->|"/api/admin/* (login cookie)"| API
  S -->|"/api/server/* (login cookie)"| API
  U -->|"/reports, /generate"| API
  B -->|"/api/analytics/* (login cookie)"| API
  subgraph Service["FastAPI service (one process)"]
    API["HTTP API<br/>backend/app routers"] --> R["Renderer<br/>rendering/engine.py"]
    API --> X["Expressions<br/>expressions/jexpr.py"]
    API --> J["JRXML import<br/>importers/jrxml.py"]
    R --> X
  end
  API -->|"read-only queries"| M[("Data sources<br/>MongoDB, SQL")]
  API --> F[("System storage<br/>files, SQL or MongoDB")]
  API --> P[("data/analytics<br/>Parquet (DuckDB)")]
```

| Part | Here | Purpose |
|---|---|---|
| Report designer | `/designer` | Build reports: bands, elements, palette, outline, properties, query, preview, source |
| Workspace / project folder | `data/workspace/` | The designer's drafts. Saving never changes the server |
| Report repository | `data/reports/` + `/server` | Published reports in folders; run, edit properties, copy/move, history |
| Report file | `.mrd` file | One file with the whole report (query, parameters, adapter, design, images) |
| Data Adapter | `data/connections.json` + `data/private_secrets.json` | Named database connections; secrets kept apart |
| Fill and export engine | `rendering/engine.py` + `expressions/jexpr.py` | Fills the design with data and draws PDF / Excel / CSV |

---

## 2. Repository layout

```text
backend/app/               The service (Python package); start: `uvicorn backend.app.main:app` — see §3
frontend/                  React source (Vite, several pages) — see §4
  index.html, server.html, admin.html, analytics.html   page entry points → built into ui/app/
  src/ (designer)  src/server/  src/admin/  src/analytics/  src/portal/ (page shell)  src/shared/ (theme, nav,
  folders, adapters)
ui/                        What the service serves: app/ (built React pages), index.html + runner.* (/ui, plain JS),
                           embed/ (embed SDK and viewer), brand/ (logo, favicon, theme)
frontend/tests/browser/    browser tests: chrome.mjs (DevTools protocol driver), harness.mjs, serve.py, *.test.mjs
tests/                     pytest suite (≈430 tests), JRXML fixture, service_names.py (every module's names in one
                           namespace, for the older tests)
postman/                   Collection + environment for every endpoint (Admin → Tools offers them for download)
tools/                     postman/ (collection builder, demo data), embed/ (example page), theme/ (runner dark CSS),
                           perf_baseline.py + perf_targets.json (performance baselines, DEPLOYMENT.md 4b)
deploy/                    docker-compose.yml (PostgreSQL + 2 instances + nginx HTTPS), nginx.conf
data/                      Runtime data — never in git or in the Docker image (see §6)
.github/workflows/ci.yml   CI: ruff + pytest (with PostgreSQL, MySQL, MongoDB, SQL Server, Oracle), frontend build,
                           Docker build and start
pyproject.toml             Project metadata, ruff (lint) and pytest settings
requirements*.txt          Runtime / development dependencies
Dockerfile, .dockerignore  Multi-stage image: builds the frontend, then the Python service (no data inside)
docs/SETTINGS.md           Every setting with a comment (.env is made by python -m backend.app.setup and never committed)
README.md, ARCHITECTURE.md, DEPLOYMENT.md, TESTING.md, README_roman_urdu.md   Documentation
```

---

## 3. Backend (`backend/app`)

```text
backend/app/
  main.py                  `app = make_app()` — the ASGI entry point
  factory.py               make_app(): builds the context, the FastAPI app, the access/log middleware, then each router
  context.py               create_context(): start-up work and shared state (settings, repository cache, Mongo clients),
                           then binds the service functions onto ctx
  services/                the helpers the routers share; each function takes ctx first
    guards.py              report access (signed links / token), admin/designer tokens, /server sessions, JSON bodies
    connections.py         Mongo clients, adapter kind, SQL adapters, connection tests (all adapter types)
    runs.py                run a report (MongoDB pipeline or SQL), subreports, drafts, previews, files
    repository.py          save/delete/copy reports and folders, summaries, the /server resource page
    workspace.py           designer drafts and their publish status
    history.py             history of each server report
    versions.py            every saved version of a server report; the repository revision (several instances)
    access.py              folder permissions applied to /server, schedules and subreports
    accounts.py            /admin user helpers
  routers/                 one module per area; each has register(app, ctx)
    pages.py               /, /login, /ui, /admin, /designer, /server, /analytics
    designer.py            query parse, JRXML import, design validate/render, draft preview/run, local bootstrap
    repository.py          /api/admin/reports…, /api/admin/folders… (token access)
    connections.py         /api/data-sources… (data sources; each belongs to one part)
    workspace.py           /api/admin/workspace… and Publish
    server_portal.py       /api/server/… (login session: repository, resources, copy/move, upload/download, versions)
    jobs.py                /api/server/schedules…, /api/server/runs…, run in background
    users.py               /api/admin/users…
    system.py              /health, /ready, adapter status, whoami, logs, audit
    generate.py            /reports and /generate/<ID>.<format>
    home.py                /api/home (summary by right for /home)
    analytics.py           /api/analytics/… (datasets, relationships, dashboards, query, .mdash and `.pbit` / `.pbix` import),
                           /api/server/dashboards/…, /api/admin/analytics/… and /api/v1/analytics/…
    api_keys.py, public_api.py, embed.py   API keys, the public API v1 (/api/v1/…), embedding
    admin_tools.py         branding, system database, Postman files, capacity
  config.py                Settings from environment variables
  constants.py             Patterns, roles, formats, cookie names, PROJECT_ROOT
  logs.py                  Logger, rotating log file, reading log entries
  security/                access.py (areas, client IP, admin IP allow-list) · secrets.py (private secrets, .env)
                           · users.py (accounts, password hashes, session cookies) · permissions.py (folder rules:
                           none / run / manage) · headers.py (CSP, HSTS, body
                           size limit) · shared_state.py (sign-outs and failed sign-ins seen by every instance)
  storage/                 store.py (the document store: files or PostgreSQL) · files.py (data directory, folders,
                           storage keys) · audit.py (run history) · migrate.py (copy a data directory into PostgreSQL)
  jobs/                    schedule.py (recurrence, next run, relative dates) · runner.py (scheduler thread + worker
                           pool) · store.py (schedules, runs, output files) · mailer.py (SMTP)
  connectors/              mongodb.py (connection checks, run a pipeline) · sql.py (PostgreSQL, MySQL/MariaDB, SQL
                           Server, Oracle: test, read-only run, Read Fields) · profiles.py (data adapters, their type
                           and secrets) · mongo_fallback.py (in-process pipeline stages) · errors.py ·
                           options.py (Advanced Connection Options: TLS files and SSH tunnel applied only where a
                           connection opens, never in comparisons or summaries) · tunnel.py (paramiko SSH tunnels on
                           127.0.0.1, host key checked against the trusted SHA256 fingerprint)
  queries/mongo_query.py   Query parsing: Mongo shell / JSON / JS / Python, runCommand (as in .jrxml), $P{}, read-only checks
  queries/sql_query.py     SQL report queries: one read-only statement, $P{} bound, $X{IN,…} lists, $P!{} refused
  definitions.py           ParameterSpec, ReportDefinition, saved JSON → definition, repository loader, parameter values
  mrd.py                   The .mrd file format
  rendering/
    engine.py              Design validation and the fill engine (PDF, pixel-perfect and table Excel/CSV)
    outputs.py             Simple table outputs and render_report_output() (band design or simple table)
  expressions/jexpr.py     Safe interpreter for the Java-like report expressions ($F{}, $P{}, $V{})
  importers/jrxml.py       .jrxml report files → report definition + design
  importers/supported.py   what a .jrxml or .pbit / .pbix import converts (the list, and a scan of one file)
  analytics/               settings.py (ANALYTICS_* limits, data/analytics folder) · store.py
                           (validation and CRUD of datasets, relationships, dashboards, import history) ·
                           importer.py (run the dataset query, flatten records, write Parquet with DuckDB, read
                           its columns) · engine.py (visual spec → checked, parameter-bound DuckDB SQL; joins over
                           relationships; cross-filters; row and time limits) · refresher.py (background imports,
                           scheduled refresh called from the job scheduler, recovery after a restart) ·
                           bundle.py (a dashboard with its datasets as one .mdash file: export, check, install) ·
                           powerbi.py (a .pbit template, or the report part of a .pbix → page bundles: tables, visuals, measures)
  healthcheck.py           Container liveness probe
```

**How a request is served.** `make_app()` calls `create_context()` once: it reads the settings, prepares the data
folder, logging and the admin token, and loads the repository into `reports_by_id`. `bind_services(ctx)` then puts
every function of `services/` on `ctx` with `ctx` already filled in. Each router's `register(app, ctx)` takes the
helpers it needs from `ctx` and adds its endpoints. Shared state (`reports_by_id`, `state`, `settings`) is changed in place, so every
router sees the same objects. Lower layers (`storage`, `security`, `connectors`, `queries`, `definitions`,
`rendering`) never import the routers or the context.

**Rules**

* A new endpoint goes into the router of its area; a helper used by several routers goes into a `services/`
  module (first parameter `ctx`, listed in that module's `__all__`).
* To replace a function in tests, patch it where it is defined, e.g. `monkeypatch.setattr(core.mongodb,
  "MongoClient", Fake)` (`core` = `tests/service_names.py`). Call sites reach `MongoClient`, `_execute_report_pipeline` and `_append_report_audit`
  through their module for exactly this reason.
* `ruff check .` (undefined/unused names, imports) and `pytest` must pass; CI runs both.

### 3.1 Responsibilities in more detail

| Part | What it does | Why |
|---|---|---|
| Settings, data directory | `Settings.from_env()`, `data_directory()` (`REPORTING_DATA_DIR`) | Everything is configured with environment variables; data lives in one mountable folder |
| Logs | Rotating `data/logs/service.log`, request logging middleware | Admins read logs on `/admin → Logs` without server access |
| Access policy | Enabled areas (`REPORTING_ENABLED_AREAS`), admin IP allow-list, trusted proxies | The same image can run as a public runner or an internal designer instance |
| Users and sessions | PBKDF2 password hashes in `users.json`, signed HttpOnly session cookie, roles viewer/designer/admin, lockout after failed logins | `/server` needs real, named user accounts |
| Query parsing | Mongo shell / aggregation JSON / JavaScript / Python pipeline literal, the `runCommand` and `collectionName/findQuery` forms of `.jrxml` reports, `$P{}` → parameters, read-only stage check | Queries copied from existing `.jrxml` reports work unchanged; nothing in a query can write to the database |
| Report definitions | `_dynamic_report()` turns saved JSON into a `ReportDefinition` (parameters, columns, pipeline builder); `discover_reports()` loads the repository | One validated, in-memory object per published report |
| Connections | `load_connection_profiles()`, `_profile_credentials()`, `get_connection()` (cached `MongoClient`s) | Adapter names are public; URLs/passwords stay in `private_secrets.json` or environment variables |
| Outputs | `render_report_output()` picks the band designer or the simple table output; subreport loader | `/generate`, `/server` and the admin "Run" share one code path |

### 3.2 `rendering/engine.py` — filling and drawing a design

* `validate_design(design, columns, parameter_names)` — the only gate for a design. It rebuilds every element
  from an allow-list (types, sizes, colours, fonts, expressions, images ≤ 2.5 MB), so the renderer only ever
  sees clean data. Unknown `$F/$P/$V` names are refused here, not at run time.
* `_Render` — the fill engine (data rows in, laid-out pages out):
  * rows → calculated fields → **dataset filter expression** → sort → groups;
  * variables (Sum/Count/Average/Min/Max/First, reset per report or group);
  * a section can have several bands: `bands.detail.more: [{height, elements, printWhenExpression}]` is Detail 2, 3… (the
    same for Summary, Title, headers, footers and groups); each band may have its own `printWhenExpression`
  * own fonts (`app/fonts.py`, TrueType files in the system database) and Urdu / Arabic text (`rendering/rtl.py` orders each
    line, `rendering/shaping.py` joins letters with HarfBuzz by the font's own tables, Nastaliq too; without the `uharfbuzz`
    package `rtl.py` joins Naskh letters itself)
  * bands in the usual order (the same as in `.jrxml`): Background, Title, Page Header, Column Header, group headers, Detail, group
    footers, Column Footer, Page Footer / Last Page Footer, Summary, No Data;
  * report properties: When No Data Type, Title / Summary on a new page, Float column footer, Ignore pagination;
  * stretch-with-overflow, Print When, Evaluation Time (two passes so "Page X of Y" and report totals are right);
  * components that print many records — **Table, Crosstab, List, Subreport** — expand into rows, break
    across pages and repeat their header.
* Outputs: `render_design_pdf` (ReportLab), `render_grid_xlsx/csv` (pixel-perfect: every printed element in
  its cell, merged, like a pixel-exact spreadsheet export), `render_design_xlsx/csv` in table mode (one row per record).

### 3.3 `expressions/jexpr.py` — expressions

A small tokenizer + parser + evaluator for the Java-like expressions that `.jrxml` reports use (`$F{A}.equals("x")`,
`new SimpleDateFormat(...)`, ternaries, `DecimalFormat`, `Math`, `String` and `Date` methods). It never calls
Python `eval`; unknown methods are errors. Used for text fields, Print When, filters, computed parameters.

### 3.4 `importers/jrxml.py`

Reads a `.jrxml` (bands, static/text fields, lines, rectangles, images, groups, variables, parameters,
MongoDB query) and returns our report + design plus a list of warnings for what could not be converted.

`importers/supported.py` keeps the list of what an import converts (*yes*, *partly* with a note, *no*), built from the
importers' own tables (`jrxml.ELEMENTS`, `jrxml.BANDS`, `jrxml.CALC_MAP`, `powerbi.VISUAL_TYPES`, `powerbi.DECORATIVE`,
`powerbi.DAX_AGG`), so changing an importer changes the list. `scan_jrxml` / `scan_dashboard` count what one file has;
`/api/admin/jrxml/import` and `/api/analytics/powerbi/inspect` return that as `features`, and the Designer and
Analytics show it before the import is applied (`frontend/src/shared/SupportedImports.jsx`). The whole lists:
`GET /api/admin/jrxml/supported` (Designer) and `GET /api/analytics/powerbi/supported` (Analytics, with Designer or Admin).

### 3.5 HTTP API (the routers)

| Group | Paths | Who |
|---|---|---|
| Report access | `/generate/{ID}.{pdf,xlsx,csv}`, `/reports`, `/reports/connections/{id}/status` | Websites (signed link, `X-Report-Token`) or admin token |
| Pages | `/login`, `/home`, `/designer`, `/server`, `/admin`, `/analytics`, `/ui` | Browser (signed in; each page needs its right) |
| Designer workspace | `/api/admin/workspace…`, `/publish` | Designer or admin token |
| Designer tools | `/api/admin/query/parse`, `/designer/render`, `/designer/validate`, `/drafts/preview`, `/drafts/run`, `/jrxml/import`, `/jrxml/supported`, `/api/admin/fonts…`, `/api/admin/patterns…` (saved format patterns, `app/patterns.py`) | Designer or admin token |
| Repository (token) | `/api/admin/reports…`, `/api/admin/folders…` | Designer (read/save), admin (delete) |
| Data sources | `/api/data-sources…` (older: `/api/admin/connections…`) | The right of their part (`services/adapter_areas.py`); Admin: all |
| `/server` portal | `/api/server/login`, `/repository`, `/reports/{id}` (details, edit, copy, move, file, run), `/upload`, `/folders…`, `/connections` | Session cookie; viewer < designer < admin |
| Administration | `/api/admin/users…`, `/logs…`, `/audit`, `/whoami` | Admin token |
| Health | `/health`, `/ready` | Open (status only; details after sign-in) |
| Analytics | `/api/analytics/info`, `/datasets…` (test, import, refresh, rows, refreshes), `/relationships…`, `/dashboards…` (+ `/file`, `/import`), `/powerbi/inspect`, `/powerbi/import`, `/query`, `/query-batch` | Session: Analytics right (datasets and the model also Designer or Admin) |
| Server dashboards | `/api/server/dashboards/{id}` (+ `/query-batch`, `/file`, `/move`), `/api/server/dashboards/upload` | Session with the Report Server right; folder permissions |
| Analytics administration | `/api/admin/analytics` (+ `/datasets/{id}/refresh`, `/schedule`, `DELETE /datasets/{id}`, `/dashboards/{id}/owner`, `/cleanup`) | Admin right |
| Public analytics | `/api/v1/analytics/datasets`, `/dashboards…`, `/query`, `/datasets/{id}/refresh` | API key (its folders) |

---

## 4. Frontend

Built with Vite into `ui/app/` (`cd frontend && npm run build`). Four React pages (designer, `/server`, `/admin`,
`/analytics`) share `ContextMenu`, `portal/Shell`, `shared/` (theme, nav bar, folder tiles, adapter logos) and the
API helpers.

### 4.1 Designer (`frontend/src`)

| File | Responsibility |
|---|---|
| `App.jsx` | Layout (left: Repository explorer and Outline; tabs Setup / Design / Source / Preview; right: Palette and Properties — each panel shown or hidden on its own), keyboard shortcuts, dialogs, save / publish / open file |
| `Ribbon.jsx` | The ribbon (File, Home, Insert, View…), panel toggles, theme panel |
| `store.js` | Reducer: report fields, design, undo/redo history, selection, armed palette tool |
| `designModel.js` | Pure functions on the design JSON: bands, elements, defaults, palette, rename/refactor |
| `arrange.js` | Multi-select, align/distribute/size, clipboard, snapping and smart guides |
| `templates.js`, `TemplateGallery.jsx` | Layout templates: blank, letter, table, form, certificate |
| `Canvas.jsx` | Visual editor: bands, elements, drag/resize, rulers, guides, rubber band, arrange toolbar |
| `panels.jsx` | Repository explorer trees (Workspace, Server, Data Adapters), Outline, Palette, adapter wizard |
| `outlineActions.js` | Every right-click menu (report, band, element, parameter, field, variable, canvas) |
| `Properties.jsx`, `ComponentProps.jsx` | Property tabs for the report, bands, elements and data components |
| `query/` | Query page: `QueryHelper.jsx` + `queryHelper.js` (typed filters and drag & drop: a value keeps the type it has in the data, so `"123"` stays text), `Grid.jsx` and `DocViews.jsx` (Columns, Tree and JSON views of a result) |
| `SetupForm.jsx`, `DatasetQueryDialog.jsx` | Report details, data adapter, query, fields, parameters, filter and sort |
| `ComponentWizard.jsx`, `ExpressionEditor.jsx`, `PublishDialog.jsx` | Table/Crosstab/Subreport wizards, expression editor, publish |
| `SourceView.jsx`, `mrd.js` | Source tab (definition as JSON, validated Apply) and the `.mrd` file format |
| `Preview.jsx` | Runs the draft on a data adapter and shows/exports the result |
| `api.js` | Fetch helper for `/api/admin/*` (session cookie) |

### 4.2 `/server` (`frontend/src/server`)

`ServerApp` (folder tree, reports and dashboards, right-click menus, clipboard), `ResourcePanel` (Run · Overview ·
Parameters · Data Source · Query · History · Versions · Schedules), `UploadDialog` (Add Resource: `.mrd`, `.jrxml`,
`.mdash`), `DashboardViewer`, `PermissionsDialog`, `Schedules`, `RunPanel`, `serverApi` (cookie session).

### 4.3 `/admin` (`frontend/src/admin`)

Overview, Users & rights, API keys (and embedding), Data sources, Analytics (datasets, schedules, owners, recent
imports, disk use and limits), Branding, System database, Developer tools, Logs (service log, run log, audit trail).

### 4.4 `/analytics` (`frontend/src/analytics`)

`AnalyticsApp` (side list, `#dash/…`, `#ds/…`, `#model`, `#ml`, `#embed/…` addresses), `DatasetEditor` (source, test, import, column
model, import history), `ModelView` (relationships), `Dashboard` (12-column grid, drag/resize, cross-filter chips,
slicers), `VisualEditor` (visual type, fields wells, filters, format), `Visual` (ECharts 5 charts, KPI, table,
slicer, map, ML; the validated palette for light and dark), `PowerBiImport` (the .pbit/.pbix dialog: pages, tables → datasets; `pbix.js` takes only the report part out of a .pbix in the browser),
`worldMap.js` (country borders from world-atlas, loaded only for a map), `MlLab` / `MlSetup` / `MlResult` / `mlModels.js`
(machine learning; the models are numpy code in `backend/app/analytics/ml.py`), `EmbedGuide`,
`api.js` (fetch helper and the visual → query spec).

---

## 5. The data model

**Report definition** (what is saved, published and put in a `.mrd` file):

```json
{
  "id": "BRANCH_REPORT", "title": "Branch report", "description": "", "folder": "Finance",
  "connectionId": "default", "collection": "Orders",
  "queryLanguage": "mongosh", "querySource": "db.Orders.aggregate([...])",
  "parameters": [{ "name": "StartDate", "type": "date", "label": "Start date", "required": true }],
  "columns": ["Branch", "Amount"],
  "formats": ["pdf", "xlsx", "csv"], "defaultFormat": "pdf",
  "design": {
    "page": { "width": 595, "height": 842, "margins": {}, "sheetLayout": "grid", "whenNoDataType": "Auto" },
    "calculatedFields": [], "groups": [], "variables": [], "sort": [], "filterExpression": "",
    "bands": { "title": {"height": 50, "elements": []}, "detail": {}, "groupHeaders": {}, "groupFooters": {} }
  }
}
```

**`.mrd` file** = that JSON inside `<mongoReportDefinition version="1"><definition encoding="json">…</definition></mongoReportDefinition>`.
The Source tab shows and edits exactly this JSON (pictures shortened to `@image:<id>`).

*Why JSON and not JRXML?* The engine is our own, not the Java library that runs `.jrxml` files, so a JRXML we wrote could
not be run there anyway and would hide features (subreports with their own query, pixel-perfect grid export) or
lose ours. JRXML is supported **in** (import); `.mrd` is the native format and `.jrxml` stays an import format.

---

## 6. Storage (`REPORTING_STORAGE`: `files`, `sql`, `mongodb` or `postgresql`)

Two layers, both on the backend the client already has:

* **Document store** — `storage/store.py` (`get_store()`): key → JSON document, binary file, folder or log line.
  `files` = the data directory; `sql` = `storage/sql_store.py` (`rs_documents`, `rs_lines` on SQL Server, Oracle,
  MySQL, PostgreSQL or SQLite through SQLAlchemy Core); `mongodb` = `storage/mongo_store.py` (`rs_documents`,
  `rs_lines`, GridFS `rs_files` for files over 15 MB); `postgresql` = the older native tables.
* **System database** — `backend/app/db/` (`get_records()`): typed records with the same fields everywhere
  (`db/model.py`): `rs_report_runs` (one per execution) and `rs_audit_events` (append-only, hash chain).
  Backends: `db/files.py` (JSON lines in `data/records/`), `db/sql.py` (numbered `MIGRATIONS`, `rs_schema_version`),
  `db/mongo.py` (`$jsonSchema` validators, indexes, unique `seq`). `services/records.py` writes them
  (`log_run`, `audit_event`).
* **Monitoring** — `monitoring.py`: `METRICS` counts every run in `services/records.log_run` (channel, status,
  duration, data source) and schedule e-mails / deliveries not sent (`jobs/runner.py`); `Monitor` (started in the
  lifespan) checks the system database and the alert rules every minute, keeps firing alerts and their history, and
  notifies by log, audit trail, e-mail and webhook. `routers/monitoring.py`: `/metrics` (Prometheus text),
  `/api/admin/monitoring`; UI `admin/MonitoringTab.jsx`.
* **Upgrades** — `db/recovery.py`: `upgrade_guard()` wraps the start-up work (context.py, setup.py,
  reset_password.py): a new version or a pending schema step → backup `.zip` first, then `rs_upgrade_log` rows per
  step (`apply_migrations` in `db/sql.py`) and per version; `python -m backend.app.db.recovery` status / backup / list /
  verify / restore. Rehearsed on every backend in `tests/test_migration_recovery.py`.
* **Typed entities** — `db/entities.py` (`get_entities()`): `rs_users`, `rs_api_keys`, `rs_folder_permissions`,
  `rs_report_versions`, `rs_report_history`, `rs_job_schedules`, `rs_job_runs`, `rs_analytics_datasets`,
  `rs_analytics_relationships`, `rs_analytics_dashboards`, `rs_analytics_refreshes` (SQL migration step 4, MongoDB
  schema version 4) with real columns (composite keys, indexes; JSON kept as text so
  `$match` keys survive; unknown fields in an `extra` column). `db/upgrade.py` moves the older JSON documents
  into them at start-up (originals kept under `migrated/`). On SQL and MongoDB, `storage/routed.py` also
  sends the document keys of reports (`reports/<folder>/<ID>.json` → `rs_reports`), drafts (`workspace/…` →
  `rs_drafts`), folders (`rs_folders`) and data adapters (`connections.json` → `rs_data_sources`) to tables, so the
  callers keep their keys; it moves the earlier documents once (`move_routed_documents`). Still documents: private
  secrets, the repository revision and sign-in state (`meta/`), and run output files (`jobs/output/`).
  `security/audit_trail.py` maps changing routes to audit actions.

Rules that keep the backends interchangeable: ids (time-ordered, 32 hex) and timestamps (UTC, milliseconds) are
made by the app; no stored procedures, triggers or vendor-only types; organisation, masking and the hash chain are
done in Python; one write touches one row/document. `tests/test_system_db.py` runs the same tests on files, SQLite,
MongoDB, PostgreSQL, MySQL, SQL Server and Oracle (the last four in CI).

Several app instances can share one repository; each instance reloads its report list when the repository
revision changes (`services/versions.refresh_if_changed`). Move an existing data directory with
`python -m backend.app.storage.migrate --url <database URL>`.

| Key | Content | In git? |
|---|---|---|
| `reports/<folder>/<ID>.json` | Published reports (the server repository) | No |
| `workspace/<folder>/<ID>.json` | Designer drafts (+ publish status) | No |
| `folders.json` | Repository folder list | No |
| `connections.json` | Data adapter names, folders, how to find their secrets | No |
| `private_secrets.json` | Admin token (local use), adapter URLs/passwords | **Never** |
| `users.json` | `/server` accounts (password hashes) | **Never** |
| `history/<ID>.json` | What happened to each server report | No |
| `versions/<ID>/<n>.json` | Every saved version of a server report (last 50) | No |
| `jobs/schedules.json`, `jobs/runs.json`, `jobs/output/` | Schedules, background/scheduled runs, their files | No |
| `meta/…` | Repository revision, signed-out sessions, failed sign-ins | No |
| `api-keys.json` | API keys (SHA-256 of the secret only) | **Never** |
| `records/` (files backend) | Run log and audit trail; in a database: `rs_report_runs`, `rs_audit_events` | No |
| `audit/`, `logs/` | Older run history (read by the migration tool), service log (always a file) | No |

Writes go through `_write_json_atomically` (temp file + rename), so a crash never leaves half a file.

**Many admins at once.** Accounts are written one at a time (`db/people.save_user` / `delete_user`: one row of
`rs_users` and that user's rights) under one lock (`people.WRITE_LOCK`). Creating an account checks the name and
saves it inside that lock, so the same name sent twice at once makes one account (409 for the rest). Sign-in and
every request read only their own account (`people.find_user`), not the whole list. This was found by
`tools/sanity_test.py setup`: when 1000 users were made 8 at a time, 7 lost their rights and one name could be made
8 times, because every change wrote the whole list back from an older copy. Test: `tests/test_users_concurrency.py`.

**Nothing slow on the event loop.** Handlers run in worker threads (`offload.ThreadedRoute`, up to
`REPORTING_WORKER_THREADS`, default 200; AnyIO's own 40 were all taken at 250 users). The HTTP middleware in
`factory.py` runs on the event loop, so its storage work (the repository revision check, the audit event of a change)
goes to a worker thread too. Audit events are appended one at a time per process (`db/base._AUDIT_LOCK`); the
retry on a taken number is left for other instances. With 32 threads this went from 296 to 807 events a second, and
the slowest one from 627 ms to 42 ms.

---

## 7. Main flows

1. **Design** → Setup (name → ID, adapter, query, *Read fields*) → choose a layout template or design freely
   → **Save** writes `workspace/…` only.
2. **Preview** → `/api/admin/drafts/preview` runs the draft's query (first 20 records) → `/designer/render` →
   PDF in the viewer; Export uses the same data.
3. **Publish** → the workspace JSON is validated and copied to `reports/<folder>/` → `reports_by_id` cache
   updated → history `published`.
4. **Run** (`/server`, `/generate`, admin Run) → parameters validated → pipeline built with the values →
   MongoDB (read-only, row and time limits) → `render_report_output` → file + audit record.
5. **Subreport** → while filling, the subreport element's parameter expressions are evaluated → the published
   subreport runs its own query (cached per parameter set, ≤ 200 runs) → its bands are drawn in place.

---

## 8. Security model (summary — details in DEPLOYMENT.md)

* People sign in with named accounts and rights (Admin, Designer, Report Server, Analytics, Run reports; super
  admins); systems use API keys (folders, IP, rate limit). The admin token is for automation and first setup only.
* Sessions are HMAC-signed HttpOnly cookies (key: `REPORTING_SESSION_SECRET`, else
  derived from the admin token), revoked on logout and password change.
* Areas can be switched off per instance; admin pages can be limited to IP ranges.
* Queries are parsed as data and checked to be read-only; expressions are interpreted, never executed.
* Secrets never leave the server (adapter pages show "URL saved", not the URL) and never enter git.

---

## 9. SQL data adapters (PostgreSQL, MySQL/MariaDB, SQL Server, Oracle)

PostgreSQL (driver: psycopg 3) works like this:

| Piece | Where | What it does |
|---|---|---|
| Adapter type | `connections.json` `type: "postgresql"`; URL in `private_secrets.json` | Wizard: host, port, database, user, password, SSL → `postgresql://…`; Test runs `SELECT version()` |
| Query language `sql` | `queries/sql_query.py` | One statement starting with SELECT / WITH / VALUES / TABLE; data-changing words, `INTO` and row locks refused; `$P{x}` → bound value; `$X{IN, col, P}` / `$X{NOTIN, …}` → `col = ANY(list)` (empty list = no filter); `$P!{}` refused |
| Running | `connectors/sql.py` `run_query` | `default_transaction_read_only=on`, `read_only=True`, `statement_timeout` = `REPORT_MAX_TIME_MS`, at most `REPORT_MAX_ROWS` (+1 to detect "too many"); Decimal/UUID/time values made plain |
| Read Fields | `POST /api/admin/query/fields` → `describe` | `SELECT * FROM (<query>) LIMIT 0` with NULL parameters: column names, no rows |
| Run path | `services/runs.run_report_rows` | SQL report → SQL adapter; Mongo report → Mongo adapter; a mismatch is a clear 422. `/generate`, `/server`, preview, subreports all use it |
| Errors | `ConnectorQueryError` | Designers see the database message (password removed); `/generate` callers see a generic 503 and the log has the details |

Safety is two layers: the query check, and the read-only transaction in the database (a write that slips past the
check — e.g. `nextval()` — is still refused; the tests prove it on a real PostgreSQL in CI). Give the adapter a
database user with SELECT rights only.

MySQL / MariaDB, SQL Server and Oracle are in the same module (one `Dialect` each):

| Kind | Driver | URL | Read-only / time limit | Read Fields |
|---|---|---|---|---|
| `mysql` | PyMySQL | `mysql://` or `mariadb://user:pw@host:3306/db[?ssl=true]` | `START TRANSACTION READ ONLY`, `max_execution_time` (MariaDB: `max_statement_time`) | `… LIMIT 0` |
| `sqlserver` | pymssql | `sqlserver://user:pw@host:1433/db` (SQL login) | no read-only mode in SQL Server: every query is **rolled back**; `LOCK_TIMEOUT` + query timeout | `TOP 0` (WITH / ORDER BY: runs the query, reads no row) |
| `oracle` | python-oracledb (thin) | `oracle://user:pw@host:1521/service_name` | `SET TRANSACTION READ ONLY`, `call_timeout` | `… WHERE 1 = 0` |

Placeholders follow the driver: `%(name)s` (psycopg, PyMySQL, pymssql) or `:name` (Oracle); `$X{IN, …}` becomes
`col = ANY(array)` on PostgreSQL and `col IN (:a, :b, …)` elsewhere (at most 1000 values). CI tests MySQL on a real
server (`MYSQL_TEST_URL`); SQL Server and Oracle are tested with stand-in drivers.

### 9.1 More data sources (`connectors/sources.py`)

The same read-only SQL and `$P{…}` / `$X{IN …}` parameters work on these too, so reports, Analytics datasets, the
Query workspace (SQL tab, builder, examples) and ETL pipelines need nothing of their own:

| Kind | How it is read | Read-only |
|---|---|---|
| `mariadb` | PyMySQL (`mariadb://…`) | as MySQL |
| `snowflake` | snowflake-connector-python (`snowflake://user:pw@account/DB/SCHEMA?warehouse=…&role=…`) | `STATEMENT_TIMEOUT_IN_SECONDS`, never committed; give a SELECT-only role |
| `clickhouse` | HTTP(S) port, `{name:Type}` parameters | `readonly=2` (the server refuses writes), `max_execution_time` |
| `elasticsearch` | the SQL API `/_sql`, `?` parameters, pages by cursor | read by nature |
| `redis` | SCAN + HGETALL / GET (read commands only); each key prefix becomes a DuckDB table (`user:1` → `user`) | nothing is written to Redis |
| `sqlite`, `duckdb` | an uploaded database file, opened read-only | `mode=ro` / `read_only=True` |
| `files` | uploaded CSV, TSV, Excel (each sheet), JSON / NDJSON, Parquet → Parquet tables in `sources/<id>/` | DuckDB in-process |
| `gsheets` | a Sheet shared as "Anyone with the link" (Excel export, every tab a table), read again after 5 minutes | DuckDB in-process |

DuckDB runs with `enable_external_access = false`, only the source's own cache folder in `allowed_directories`, and
`lock_configuration = true`: a query cannot read other files of the server (`read_csv('…')`, `read_text`, a path in
FROM). Uploads: `POST /api/data-sources/{id}/files` `{kind, name, file: base64}` (100 MB each, 40 files), `GET` lists
the files and tables, `DELETE …/files/{name}`; `POST /api/data-sources/sheet {link}` reads a Sheet now.
Tests: `tests/test_more_sources.py` (Redis, ClickHouse and Elasticsearch with stand-ins).

## 10. Sub-datasets and the Table editor (`Dataset1` and the "Table" tab)

`design.datasets = [{ name, connectionId, queryLanguage, collection, querySource, fields, parameters }]`
(Dataset and Query → **Datasets** tab). A Table or Crosstab gets `datasetName` and `datasetParameters` (expressions
in the report's scope, like a dataset run in `.jrxml`); a dataset parameter without a value takes the report parameter of
the same name. The query is checked like a report query when publishing (`definitions.compile_dataset`) and runs
through `services/runs.dataset_loader` (cached per parameter set, at most 200 runs, read-only as always). Without an
adapter the designer preview shows sample records; a failing dataset prints its error in place of the table.

Double-clicking a Table opens the **Table editor** (`TableEditor.jsx`): Column Header / Detail / Column Footer cells
side by side, click to edit, drag a column edge to resize, add / move / delete columns, pick the dataset and map its
parameters.

---

## 11. Not built yet

* `/metrics` (Prometheus) and alerting: today there are logs, `/health` and `/ready`.
* List and Chart elements on a sub-dataset; column groups in the Table editor.
