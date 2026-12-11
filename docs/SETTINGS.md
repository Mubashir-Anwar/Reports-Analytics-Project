# Settings (environment variables)

Every setting is optional. `python -m backend.app.setup` makes a `.env` with the two random secrets this installation
needs; add a line from the list below only to change a default. **`.env` is never committed to Git.**

Data sources (MongoDB, PostgreSQL, MySQL, MariaDB, SQL Server, Oracle, Snowflake, ClickHouse, Elasticsearch, Redis, files, Google Sheets, SQLite and DuckDB files) are not settings: they are added in the product
(Server → Data sources). There is no built-in or default data source.

```ini
# ------------------------------------------------------------------ management access
# Admin token: only for automation (X-Admin-Token on /api/admin/*). People never sign in with it.
# Empty: the service makes one by itself. Set a long random value to call the API from scripts.
REPORTING_ADMIN_TOKEN=
# Optional designer token (at least 24 characters) for automation that builds or previews reports through the
# API: it cannot change data sources, delete reports or folders, or read logs. People use their own accounts.
# Generate: python -c "import secrets; print(secrets.token_urlsafe(32))"
REPORTING_DESIGNER_TOKEN=

# Sign-in: every page (/designer, /server, /admin, /ui, /analytics) uses a user account and its rights.
# The first account is made by the setup command: python -m backend.app.setup (it works for 24 hours).
# A new installation: run that command once, sign in with the temporary account it prints and make the real admin
# account (Admin → Users); the sign-in page itself no longer explains this, it only offers "Request an account".
# Account requests from the sign-in page (an admin approves or rejects them in Admin → Users → Requests).
# off = the page has no "Request an account" button and the request routes answer 404.
REPORTING_ACCOUNT_REQUESTS=on
# Against bots: the form must be open this many seconds before it is sent (people need time to fill it; 0 = no wait),
# and at most this many requests an hour from everyone together (besides 3 per computer in 10 minutes and 10 a day).
REPORTING_ACCOUNT_REQUEST_MIN_SECONDS=4
REPORTING_ACCOUNT_REQUESTS_PER_HOUR=30
# The same for "Forgot password": seconds the form must be open, and requests an hour from everyone together
# (besides 5 per computer in 10 minutes, 20 a day, and one per account every 2 minutes, 5 a day).
REPORTING_FORGOT_PASSWORD_MIN_SECONDS=2
REPORTING_PASSWORD_RESETS_PER_HOUR=60

# ------------------------------------------------------------------ which paths are served
# Comma-separated list of the areas this instance serves.
#   runner    = /ui           (report runner page)
#   admin     = /admin        (management page; also the admin-only API)
#   designer  = /designer     (report designer)
#   server    = /server       (Report Server: repository, runs, schedules, dashboards)
#   analytics = /analytics    (datasets and dashboards)
#   docs      = /docs, /redoc, /openapi.json
# /generate, /reports and /health are always served. Example for a public reporting instance:
#   REPORTING_ENABLED_AREAS=runner
REPORTING_ENABLED_AREAS=runner,admin,designer,server,analytics,docs
# Optional: only these IPs / CIDR ranges may open /admin, /designer and /api/admin/* (empty = any).
# Example: REPORTING_ADMIN_ALLOWED_IPS=10.0.0.0/8,192.168.1.0/24,127.0.0.1
REPORTING_ADMIN_ALLOWED_IPS=
# Reverse proxies whose X-Forwarded-For header is trusted for the caller IP (empty = use the direct peer).
# Example behind nginx on the same machine: REPORTING_TRUSTED_PROXIES=127.0.0.1
REPORTING_TRUSTED_PROXIES=
# Behind Cloudflare: the header that carries the visitor's IP (read only from a trusted proxy above).
# deploy/docker-compose.cloudflare.yml sets it. Example: REPORTING_CLIENT_IP_HEADER=cf-connecting-ip
REPORTING_CLIENT_IP_HEADER=

# ------------------------------------------------------------------ report access (/generate, /reports)
# required (default): a signed link, the X-Report-Token header or the admin token is needed.
# open: no check (only inside a private network; the old behaviour).
REPORTING_ACCESS_MODE=required
# Secret shared by the website and this service (at least 32 characters). The X-Report-Token header
# must equal it, and signed links are HMAC-SHA256 signed with it. Empty = only the admin token works.
# Do not write the real secret here: keep it in .env (gitignored) or the server's private settings.
# Generate: python -c "import secrets; print(secrets.token_urlsafe(48))"
REPORTING_ACCESS_SECRET=
# The longest time a signed link may stay valid (seconds).
REPORTING_SIGNED_LINK_MAX_SECONDS=3600

# ------------------------------------------------------------------ storage
# Where saved reports, connection profiles, folders, logs and the run history live.
# On a server, map this path to a persistent, writable volume.
REPORTING_DATA_DIR=./data

# ------------------------------------------------------------------ logs and audit
# Service log file (rotating). Default: REPORTING_DATA_DIR/logs/service.log. Shown on /admin → Logs.
REPORTING_LOG_TO_FILE=true
REPORTING_LOG_FILE=
REPORTING_LOG_MAX_BYTES=5000000
REPORTING_LOG_BACKUPS=5
LOG_LEVEL=INFO
# The report run history is saved locally under REPORTING_DATA_DIR/audit (also on /admin → Logs).
# MongoDB audit inserts are optional and off by default, so read-only users work.
AUDIT_DATABASE=Cascade-Local
AUDIT_COLLECTION=report_execution_audit
AUDIT_TO_MONGODB=false
# true => a report is not released when its audit record cannot be saved locally (fail-closed)
AUDIT_REQUIRED=false

# ------------------------------------------------------------------ query limits
REPORT_MAX_TIME_MS=30000
REPORT_MAX_ROWS=10000
REPORT_ALLOW_DISK_USE=false

# Optional: path to a .ttf font for Unicode/Urdu text in designer PDFs (used for every font name)
REPORT_PDF_FONT_PATH=
# Optional: a .ttf used only for Urdu / Arabic text when neither the report's font nor an uploaded font has those letters.
# Default: a font of the machine (Windows: Arial; the Docker image: Noto Naskh Arabic).
REPORT_RTL_FONT_PATH=

# ------------------------------------------------------------------ many users and big reports (DEPLOYMENT.md → "Large reports and many users")
# Reports made at the same time in this process (query + PDF/Excel). Default: CPU count, between 2 and 8.
REPORT_MAX_CONCURRENT=
# At the same time for one user / API key (API keys, tokens and links share half of all places).
REPORT_MAX_PER_CALLER=2
# How long a request waits for a free place before "busy, try again" (503 + Retry-After).
REPORT_QUEUE_WAIT_SECONDS=15
# Background CSV / Excel runs bigger than REPORT_MAX_ROWS are streamed to disk in batches (not held in memory).
REPORT_EXPORT_MAX_ROWS=1000000
REPORT_EXPORT_MAX_TIME_MS=600000
# Where those files are written (default <data dir>/exports). Shared disk when several servers run behind a load balancer.
REPORTING_EXPORT_DIR=
# Background workers per process (default 2, at most 8).
REPORTING_JOB_WORKERS=2
# Requests that can be inside a handler at once (default 200, 40 to 2000). Most of them only wait (for a report place,
# the database, a password check), so this is not CPU work; REPORT_MAX_CONCURRENT limits that.
REPORTING_WORKER_THREADS=200

# Turn on every Admin checklist item in .env (only missing values are added, nothing secret is printed):
#   python tools/harden_env.py [--https] [--test-mailbox]

# ------------------------------------------------------------------ secrets to keep (DEPLOYMENT.md → "What to keep")
# Admin → Deployment record lists them as set / fingerprint (never the value); check a copy with
#   python -m backend.app.deploy_record --fingerprint
# The git commit an image was built from, shown in the deployment record (a checkout finds it in .git itself).
REPORTING_BUILD_COMMIT=
# Signs sign-in sessions and API-key links. Unset = derived from REPORTING_ADMIN_TOKEN (changing that token then signs everybody out).
REPORTING_SESSION_SECRET=
# Encrypts data-source passwords at rest (Fernet key or a passphrase of 32+ characters). Losing it = re-enter adapter passwords.
REPORTING_SECRETS_KEY=

# ------------------------------------------------------------------ analytics: datasets and dashboards (DEPLOYMENT.md → "Analytics")
# Where imported datasets are kept as Parquet files (default <data dir>/analytics). Back it up, or re-import after a restore.
# Several servers behind a load balancer: a shared disk, so every server reads the same files.
REPORTING_ANALYTICS_DIR=
# Most records one dataset import may read, and how long it may take.
ANALYTICS_IMPORT_MAX_ROWS=5000000
ANALYTICS_IMPORT_MAX_TIME_MS=1800000
# Most rows one visual returns, and how long its query may run.
ANALYTICS_QUERY_MAX_ROWS=5000
ANALYTICS_QUERY_TIMEOUT_SECONDS=30
# Memory and CPU threads one analytics query may use (DuckDB), e.g. 512MB, 2GB.
ANALYTICS_MEMORY_LIMIT=1GB
ANALYTICS_THREADS=2
# Imports running at the same time in this process, and the shortest scheduled refresh interval.
ANALYTICS_REFRESH_WORKERS=1
ANALYTICS_MIN_REFRESH_MINUTES=15
# Python scripts (the "Python scripts" right): time and memory of one script, and rows it reads per dataset / returns.
ANALYTICS_PYTHON_TIMEOUT_SECONDS=120
ANALYTICS_PYTHON_MEMORY_MB=2048
ANALYTICS_PYTHON_MAX_ROWS=1000000
# CPU time one script may use (empty = the time limit, 0 = none), the largest result it may write (MB, 0 = none), and
# scripts running at the same time on this instance (more wait for a place, up to the time limit).
ANALYTICS_PYTHON_CPU_SECONDS=
ANALYTICS_PYTHON_MAX_OUTPUT_MB=512
ANALYTICS_PYTHON_AT_ONCE=2
# A memory limit that cannot be set stops the script (fail-closed); ANALYTICS_PYTHON_MEMORY_MB=0 runs without one.
# docker: every script in a container of its own (no network, read-only, memory and CPU caps, no privileges, an
# unprivileged user; only its work folder is mounted). The image needs Python with pandas, numpy, scikit-learn and
# scipy; the service's own image works. REPORTING_PYTHON_DOCKER is the command (docker, podman …).
# bwrap: Linux, every script in a bubblewrap sandbox (no network, only Python's folders and its own folder visible;
# REPORTING_PYTHON_BWRAP is the command). off: Python scripts are switched off.
# service: the python-runner service runs every script (its own container in compose: no network, read-only, no
# secrets, capped); REPORTING_PYTHON_SPOOL is the job folder both see. REPORTING_PYTHON_REQUIRE_ISOLATION=true: a
# script never runs as a plain child process, and does not run at all while no runner answers (fail-closed).
REPORTING_PYTHON_RUNNER=process
REPORTING_PYTHON_SPOOL=
REPORTING_PYTHON_REQUIRE_ISOLATION=false
REPORTING_PYTHON_IMAGE=
REPORTING_PYTHON_DOCKER=docker
# Result cache of dashboard visuals: seconds an answer is kept and how many answers (0 = off). A dataset refresh is
# never answered from the cache (the key names the dataset's file). Measure with: python tools/analytics_benchmark.py
ANALYTICS_QUERY_CACHE_SECONDS=300
ANALYTICS_QUERY_CACHE_ENTRIES=200
# Queries that run together in one instance; the rest wait their turn (up to ANALYTICS_QUERY_TIMEOUT_SECONDS, then
# "the server is busy"). Also how many finished connections are kept for reuse. Empty = CPUs ÷ ANALYTICS_THREADS, at
# least 2, then lowered until they fit in the memory budget below. See docs/ANALYTICS_BENCHMARK.md.
ANALYTICS_QUERIES_AT_ONCE=

# ------------------------------------------------------------------ server load: memory budget and load shedding
# (backend/app/overload.py, docs/ARCHITECTURE_LOAD_AND_TOKENS.md). The memory limit is read from the container
# (cgroup); set it here only where there is none. Planned work (analytics queries + imports + reports at once) must fit
# in BUDGET_PERCENT of it. Above SHED_MEMORY_PERCENT new heavy requests (query, analytics, reports, exports, imports, AI)
# get 503 + Retry-After while pages still answer; above UNREADY_MEMORY_PERCENT /ready says 503 (no new traffic).
REPORTING_MEMORY_LIMIT_MB=
REPORTING_MEMORY_BUDGET_PERCENT=70
REPORTING_REPORT_MEMORY_MB=64
REPORTING_SHED_MEMORY_PERCENT=85
REPORTING_UNREADY_MEMORY_PERCENT=95
REPORTING_MAX_HEAVY_REQUESTS=64
REPORTING_LOAD_SHEDDING=true
# Largest answer of the Query workspace (MongoDB find / aggregate), in MB; above it the first documents are shown.
REPORTING_QUERY_MAX_MB=16
# A dataset without a refresh schedule is shown as out of date after this many hours (0 = never). A scheduled dataset
# is out of date when its last refresh failed or it missed two of its intervals plus 10 minutes.
ANALYTICS_STALE_HOURS=0
# Pipelines (the "Pipelines (ETL)" right): longest time one pipeline run may take.
ANALYTICS_PIPELINE_TIMEOUT_SECONDS=900

# ------------------------------------------------------------------ where the service keeps its own data (DEPLOYMENT.md)
# files (default) | sql | mongodb | postgresql, and the database's URL. Admin → System database can write these two.
REPORTING_STORAGE=files
REPORTING_STORAGE_URL=
# The organisation ID written on every row of the system database.
REPORTING_ORG_ID=
# Where calls per minute per API key are counted, the same for every instance: redis://host:6379/0 (Redis), db (the
# system database above), memory (this instance only). Empty = db with a shared system database, memory with files.
# When the store cannot be reached: local = each instance counts alone with limit / REPORTING_INSTANCES (the log and
# Admin → Monitoring say so), closed = every API-key call is refused (429) until it answers again.
REPORTING_RATE_STORE=
REPORTING_RATE_STORE_DOWN=local
REPORTING_INSTANCES=1

# ------------------------------------------------------------------ web address, cookies and sessions
# The address people use, for links in e-mails (password links). Empty = no such links are sent.
REPORTING_PUBLIC_URL=
# Empty = no "Source code" link. An address (https) shows one at the bottom of every page; the AGPL asks for it when you run
# a changed version: the address of that version's source.
REPORTING_SOURCE_URL=
# true behind HTTPS: cookies only over HTTPS, and the HSTS header.
REPORTING_SECURE_COOKIES=false
REPORTING_HSTS=false
# Hours until a sign-in ends (the refresh token's life); one sign-in per person at a time, and the grace seconds for
# the older one. Minutes one access token lives (1-60): after it, the next request swaps the refresh token for a new
# pair on its own (docs/ARCHITECTURE_LOAD_AND_TOKENS.md).
REPORTING_SESSION_HOURS=8
REPORTING_ACCESS_MINUTES=15
REPORTING_SINGLE_SESSION=true
REPORTING_SINGLE_SESSION_GRACE=10
# Largest request (upload) in MB; nginx's client_max_body_size must allow it too.
REPORTING_MAX_BODY_MB=25
# Request log (Admin → Logs) and the days it is kept.
REPORTING_REQUEST_LOG=on
REPORTING_REQUEST_LOG_DAYS=30

# ------------------------------------------------------------------ several instances (DEPLOYMENT.md, "Many people at once")
# all = answers requests and makes background reports; web = only answers (its runs wait in the shared queue);
# worker = makes background and scheduled reports (keep it out of the load balancer).
REPORTING_ROLE=all
# Seconds between looks at the shared queue (REPORTING_JOB_WORKERS, above: background reports per instance).
REPORTING_QUEUE_POLL=2
# Seconds between heartbeats (Admin → Capacity); an instance silent for three is taken as stopped.
REPORTING_HEARTBEAT_SECONDS=10

# ------------------------------------------------------------------ schedules and e-mail
# off = this instance never holds the scheduler (one instance at a time does, by a lease in the system database);
# seconds between looks for due schedules; days a finished output is kept.
REPORTING_SCHEDULER=on
REPORTING_SCHEDULER_POLL=20
REPORTING_OUTPUT_DAYS=30
REPORTING_TIMEZONE=UTC
# Folders a schedule may write files to, separated by ; (empty = none), and how many deliveries run at the same time (2-32).
REPORTING_DELIVERY_FOLDERS=
REPORTING_DELIVERY_WORKERS=16
# true: a webhook may call an address inside the private network.
REPORTING_WEBHOOK_ALLOW_PRIVATE=false
# true: calls out (webhooks, flows, Web API sources) go through HTTP_PROXY / HTTPS_PROXY. The proxy then looks names
# up itself, so it must refuse internal and cloud metadata addresses.
REPORTING_OUTBOUND_PROXY=false
# Traffic guard (Admin -> Traffic; the numbers are also in Admin -> Limits). off = refuse nothing.
# Each web process counts on its own: with N web instances the whole installation takes N x REPORTING_TRAFFIC_MAX_PER_SECOND
# (100 x 14 pods = 1400 calls a second), and one address N x ANON_PER_MINUTE and N x WRONG_KEYS. Blocks by the guard
# hold on the process that made them; blocks made by hand hold on all. One limit for everything: the load balancer
# (deploy/nginx.conf, deploy/kubernetes/ingress.yaml). API keys, sign-in locks and forms are counted for all together.
REPORTING_TRAFFIC_GUARD=on
REPORTING_API_BURST_PER_SECOND=10
REPORTING_TRAFFIC_MAX_PER_SECOND=100
REPORTING_TRAFFIC_ANON_PER_MINUTE=600
REPORTING_TRAFFIC_WRONG_KEYS=20
REPORTING_TRAFFIC_BLOCK_MINUTES=15
REPORTING_FLOW_PER_MINUTE=30
REPORTING_AUTOMATION_PER_MINUTE=120
# true: a Web API data source may read an address inside the private network (REPORTING_WEBHOOK_ALLOW_PRIVATE does not
# count here). The cloud metadata service is always refused.
REPORTING_API_SOURCE_ALLOW_PRIVATE=false
# true: a Web API data source with a token, key or password may use plain http. Anyone on the way can read the key: only
# for a trusted network. Without a sign-in, http always works.
REPORTING_API_SOURCE_ALLOW_HTTP_AUTH=false
SMTP_HOST=
SMTP_PORT=587
# starttls | ssl | none
SMTP_SECURITY=starttls
SMTP_USER=
SMTP_PASSWORD=
SMTP_FROM=

# ------------------------------------------------------------------ tests and tools
# 1 = do not read the .env file (the real environment only).
REPORTING_SKIP_ENV_FILE=
```

Older installations: `MONGODB_URI` and `MONGODB_DATABASE` still give a data source with the ID `default`. It can be
deleted like any other one. New installations should not use them.

## Docker Compose (`deploy/.env`)

`deploy/docker-compose.yml` reads these from `deploy/.env` (`python deploy/make_env.py` makes it with random secrets and never changes a value that is there; never commit it):

| Name | Needed | What it is |
|---|---|---|
| `STORAGE_DB_PASSWORD` | yes | Password of the PostgreSQL system database |
| `REPORTING_ADMIN_TOKEN` | yes | Long random value, for automation (the same in every instance) |
| `REPORTING_SESSION_SECRET` | yes | Long random value: signs the sign-ins |
| `REPORTING_SECRETS_KEY` | yes | Long random value: encrypts data source passwords, webhook addresses and the sensitive values of schedules |
| `REPORTING_ACCESS_SECRET` | no | Signed report links of a website |
| `REPORTING_PUBLIC_URL` | no | The address people use, e.g. `https://reports.example.com` |
| `REPORTING_TIMEZONE` | no | e.g. `Asia/Karachi` |
| `ANALYSIS_IMAGE` | no | The published image to run instead of building one, e.g. `ghcr.io/mubashir-anwar/analysis:0.3.0` |
| `REPORTING_SOURCE_URL` | no | An https address shows a **Source code** link to it at the bottom of every page (a changed version under the AGPL: your own source); empty = no link |
| `SMTP_HOST`, `SMTP_PORT`, `SMTP_SECURITY`, `SMTP_USER`, `SMTP_PASSWORD`, `SMTP_FROM` | no | E-mail for scheduled reports |

Random values: `python -c "import secrets; print(secrets.token_urlsafe(48))"`
