# Analysis — reports and dashboards in the browser

[![CI](https://github.com/Mubashir-Anwar/Reports-Analytics-Project/actions/workflows/ci.yml/badge.svg)](https://github.com/Mubashir-Anwar/Reports-Analytics-Project/actions/workflows/ci.yml)
![Version](https://img.shields.io/badge/version-0.3.0-f97316)
![Python](https://img.shields.io/badge/python-3.11%2B-3776ab)
![React](https://img.shields.io/badge/react-19-149eca)
![Databases](https://img.shields.io/badge/data%20sources-26%20kinds-16a34a)

**Analysis** connects to your databases and files, lets people **design reports** that look the same every time,
**explore numbers on dashboards**, and **run, schedule and share** both, all in the browser, behind one sign-in and one
set of rights. It only ever reads your data.

![Home: the next step, quick actions, one card per part and the Style menu](docs/screenshots/11-styles.jpg)

**Contents:** [What it does](#what-it-does) · [Screenshots](#screenshots) · [Highlights](#highlights) ·
[Quick start](#quick-start) · [Project layout](#project-layout) · [Documentation](#documentation) ·
[Quality](#quality) · [Project status and tasks](#project-status-and-tasks) · [Contributing](#contributing)

---

## What it does

| Part | Where | What you do there | Right needed |
|---|---|---|---|
| **Home** | `/home` | Your next step, quick actions, recent work: only what your rights allow | any |
| **Query** | `/query` | Look inside a database: browse tables and collections, test a query, join two sources. Read-only | Query |
| **Designer** | `/designer` | Band-based reports (invoices, statements, letters, lists) from a layout gallery; preview as PDF, Excel or CSV; publish | Designer |
| **Analytics** | `/analytics` | Datasets in a fast column store, a model across databases, dashboards with cross-filtering, maps and an ML lab | Analytics |
| **Server** | `/server` | Folders of reports and dashboards, runs, schedules, versions and folder permissions | Report Server |
| **Admin** | `/admin` | Users and rights, API keys, data sources, AI & MCP, capacity, monitoring, deployment record, logs and audit | Admin |
| API | `/api/v1/…`, `/generate/…` | Run reports from other systems and websites with API keys | API key |

"Analysis" is the default product name: an administrator can rename it and change the logo in **Admin → Name & look**.

## Screenshots

| | |
|---|---|
| ![A dashboard with its contents, header buttons and visuals](docs/screenshots/02-dashboard.jpg) | ![The Filters pane: every visual shows only the chosen cities](docs/screenshots/04-filters-pane.jpg) |
| **Analytics:** a dashboard over SQL and MongoDB data | **Filters pane:** lists, ranges and text filters on any column |
| ![Designer: the ribbon, panels and layout gallery](docs/screenshots/08-designer-design.jpg) | ![Query: data sources, SQL and rows with the Query helper](docs/screenshots/06-query.jpg) |
| **Designer:** bands, fields and a gallery of layouts | **Query:** read-only SQL or MongoDB pipelines |
| ![Report Server: folders, reports and runs](docs/screenshots/09-server.jpg) | ![Admin: the control room](docs/screenshots/10-admin.jpg) |
| **Server:** run, schedule and share | **Admin:** people, keys, data sources, AI and audit |

Short demonstration videos of every part are made with `tools/demo_video.py` (see [Demonstration videos](#demonstration-videos)).

## Highlights

- **26 kinds of data source:** MongoDB, PostgreSQL, MySQL, MariaDB, SQL Server, Oracle, Snowflake, ClickHouse,
  Elasticsearch, Redis, SQLite, DuckDB and more, plus Excel, CSV, JSON, Parquet and Google Sheets. One dashboard or
  report can join several of them.
- **Rights everywhere:** every page and API route sits behind sign-in; each part, folder and data source has its own
  rights. Passwords are kept on the server and never shown again.
- **Ask AI with rights:** a model on your own server answers only from what the person may read. It proposes changes
  as cards and acts only after **Yes**; the question, the answer and the change are linked in the audit log.
  [AI and data access](docs/AI_AND_DATA_ACCESS.md).
- **MCP both ways:** other AI tools can use Analysis as an MCP server, and Analysis can call other MCP servers.
- **Fast analytics:** up to 1 million records answer in under 50 ms, and a repeat view comes from the cache in 1 to 4 ms.
  Fifty people opening a 1-million-record dashboard at once: median 1.8 s, no failures.
  [Analytics benchmark](docs/ANALYTICS_BENCHMARK.md).
- **Know how old the data is:** "Data as of 2 hours ago" under each dashboard, and an *out of date* warning when a
  refresh failed or was missed.
- **Your own look:** PixelFX, Studio or Bold, day or night, chosen per person.
- **Scales out:** web and worker instances share one PostgreSQL system database; rate limits, sessions and the job
  queue are shared. Docker compose with nginx (HTTPS) or a Cloudflare tunnel.
- **Safe by default:** Python scripts run apart with no network and hard limits, a secret scan runs on every change,
  and API keys have their own limits, expiry and audit.

## Quick start

### With Docker (production-style)

```bash
python deploy/make_env.py                                                      # once: deploy/.env with random secrets (never commit it)
docker compose -f deploy/docker-compose.yml --env-file deploy/.env up -d --build
docker compose -f deploy/docker-compose.yml exec worker python -m backend.app.setup   # prints the first sign-in
```

### For development

```bash
python -m venv .venv && . .venv/bin/activate        # Windows: .venv\Scripts\Activate.ps1
pip install -r requirements-dev.txt
python -m backend.app.setup                           # checks the environment, makes .env and the first sign-in
python -m uvicorn backend.app.main:app --reload --reload-dir backend --host 127.0.0.1 --port 8000
```

Or all of it at once: `.\setup.ps1` (Windows) or `sh setup.sh` (Linux, macOS).

Open `http://127.0.0.1:8000/login` and sign in with the setup admin the command printed. It works for **24 hours**:
press **Create new admin** on Home and use your own account from then on (the setup admin is removed the moment your
own admin exists). Every setting: [docs/SETTINGS.md](docs/SETTINGS.md).

`--reload-dir backend` restarts the service only when its own code changes; without it, `--reload` also watches other
copies of the project (git worktrees) and a restart cuts off a Preview or Run in progress.

Frontend (React 19 + Vite 8, see `frontend/package.json`; the build goes to `ui/app/`, which the service serves):

```bash
cd frontend
npm install
npm run dev     # http://localhost:5173, API calls proxied to 127.0.0.1:8000
npm run build
```

### Want to try it?

Follow [TESTING.md](TESTING.md): a one-hour checklist on your own machine where every step says what you should see.
Use your own test server and made-up data; never point a test at a production server.

## Project layout

```text
backend/app/        FastAPI service: routers/ (one module per area), services/, security/, storage/ and db/
                    (system storage), connectors/ (MongoDB + SQL), queries/, rendering/ (PDF/Excel/CSV), expressions/,
                    importers/ (.jrxml), jobs/ (scheduler), analytics/ (DuckDB, Parquet, dashboards), ai/ (Ask AI, MCP)
frontend/src/       Designer (top level), server/, admin/, analytics/, query/, portal/ (page shell), shared/
ui/                 Served as is: app/ (built React pages), the /ui runner, embed/ (embed SDK), brand/
tests/              pytest suite (unit and integration); frontend/tests/browser/ holds the browser tests
postman/            Collection and environment for every endpoint
tools/              docs_to_pdf, analytics_benchmark, demo_video, load and security tests, secret_scan, Postman builder
deploy/             docker-compose (PostgreSQL, web and worker instances, nginx HTTPS), Cloudflare tunnel variant
docs/               Guides, settings, PDFs and screenshots
Dockerfile          Multi-stage image (frontend build, then the Python service; no data inside)
data/               Runtime data (local only: never in git or the image)
```

## Documentation

| Document | For |
|---|---|
| [docs/USER_GUIDE.md](docs/USER_GUIDE.md) | Everyone: what each part does, where and why, with step-by-step tasks |
| [docs/TECHNICAL_GUIDE.md](docs/TECHNICAL_GUIDE.md) | Developers: each part defined (code, API, storage, rights) |
| [ARCHITECTURE.md](ARCHITECTURE.md) | Backend and frontend teams: the layers and how the parts work together |
| [DEPLOYMENT.md](DEPLOYMENT.md) | Operations: settings, security, storage, several instances, API keys, embedding |
| [docs/SETTINGS.md](docs/SETTINGS.md) | Every setting and its default |
| [docs/AI_AND_DATA_ACCESS.md](docs/AI_AND_DATA_ACCESS.md) | Administrators: who the assistant reads for, what goes to the model, the audit chain |
| [docs/ASK_AI_AND_MCP.md](docs/ASK_AI_AND_MCP.md) | The assistant on a local model, with rights, and MCP both ways |
| [docs/ANALYTICS_BENCHMARK.md](docs/ANALYTICS_BENCHMARK.md) | Measured speed by dataset size and with many people at once |
| [docs/MULTI_SOURCE.md](docs/MULTI_SOURCE.md) · [docs/MORE_DATA_SOURCES.md](docs/MORE_DATA_SOURCES.md) | Several data sources in one report or dashboard; the other kinds of source |
| [docs/AUTOMATIONS.md](docs/AUTOMATIONS.md) · [docs/FLOWS.md](docs/FLOWS.md) | Signed webhooks; steps in a row (run, check, send) |
| [docs/TESTING.md](docs/TESTING.md) · [TESTING.md](TESTING.md) | Running the automated tests; testing by hand |
| [docs/SECURITY_TESTING.md](docs/SECURITY_TESTING.md) | How the security of the service is checked |
| [docs/pdf/](docs/pdf/) | Every document as a PDF, and `Analysis_Handbook.pdf` with all of them (`python tools/docs_to_pdf.py`) |
| [postman/README.md](postman/README.md) | Every API from Postman or Newman |
| [README_roman_urdu.md](README_roman_urdu.md) | The overview in Roman Urdu |

### Demonstration videos

`frontend/tests/browser/demo-record.mjs` signs in to a test server with made-up data and records each part; 
`tools/demo_video.py` turns the frames into WebM clips with captions (Home, Designer, Server, Query, Analytics, Admin):

```bash
cd frontend && node tests/browser/demo-record.mjs ../demo-frames
python tools/demo_video.py demo-frames docs/videos
```

## Quality

- **CI on every push and pull request:** lint (`ruff`), the unit tests, the integration tests against real database
  servers, the browser tests and a secret scan. See the badge above.
- **897 unit tests**, over 1,000 with the databases switched on, and 48 browser tests in a real browser.
- Every test has its own time limit and the slowest are listed on each run: [docs/TESTING.md](docs/TESTING.md).

```bash
ruff check .
pytest -m "not integration"      # no services needed
pytest -m integration            # database servers (see docs/TESTING.md)
cd frontend && npm run test:browser
```

## Project status and tasks

Version **0.3.0**. The 9.0 → 9.5 roadmap is complete: test suite split and time limits, a shared rate limit tested end
to end, Python scripts isolated in their own runner, analytics benchmarks and data freshness, the zoom bar, and the
AI audit chain. Work is tracked on the GitHub **Project board**; the task list and how to set up the board are in
[docs/PROJECT_TASKS.md](docs/PROJECT_TASKS.md).

## Contributing

Issues and pull requests are welcome: read [CONTRIBUTING.md](CONTRIBUTING.md) first. Found a security problem? Do
not open a public issue: see [SECURITY.md](SECURITY.md).
