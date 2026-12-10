# Deploying Analysis

This guide covers running **Analysis** (the reporting and analytics service; the name can be changed in
Admin → Branding) on a server: which paths to expose and to whom, logs, and how a
Java/Grizzly application connects to it. All settings are environment variables; `docs/SETTINGS.md` lists
every one with a comment.

## 1. Paths and who needs them

| Path | What it is | Who should reach it | Protected by |
|---|---|---|---|
| `/generate/<ID>.<pdf\|xlsx\|csv>` | Runs a report, returns the file | Your website / Java server (and users through it) | Signed link, `X-Report-Token`, or admin token |
| `/reports` | List of reports and their questions | Your website / Java server, the `/ui` page | Same as `/generate` |
| `/reports/connections/<id>/status` | Is a report's data adapter reachable (used by `/ui`) | The `/ui` page | Same as `/generate` |
| `/health`, `/ready` | Liveness and readiness checks | Load balancer / monitoring | Open, but only `{"status": …}`; version, database name and error text need a sign-in or `X-Admin-Token` |
| `/ui`, `/assets/*` | Report runner page | End users (usually through your app or proxy) | Page is open; its data calls need report access |
| `/designer` | Report designer | Report designers only | `REPORTING_ADMIN_TOKEN` or `REPORTING_DESIGNER_TOKEN` |
| `/admin` | Management page (data sources, logs) | Administrators only | `REPORTING_ADMIN_TOKEN` |
| `/api/admin/*` | API behind `/admin` and `/designer` | Administrators and designers | Admin or designer token (per endpoint) |
| `/analytics`, `/api/analytics/*` | Datasets, model and dashboards | Signed-in users with the Analytics right (datasets and the model: also Designer or Admin) | Sign-in session |
| `/docs`, `/redoc`, `/openapi.json` | API documentation | Developers only | Signed-in users (or `X-Admin-Token`) only; switch off in production |

### Roles

* **Admin token** (`REPORTING_ADMIN_TOKEN`): everything, including data sources (MongoDB URLs), deleting
  reports and folders, and reading logs.
* **Designer token** (`REPORTING_DESIGNER_TOKEN`, at least 24 characters): open `/designer`, create and save
  reports, preview and run them on the Designer's data sources (and Query's), connect those, import JRXML. Cannot
  touch the data sources of the Server or Analytics, delete reports or folders, or read logs (these answer `403`).
* **Report access** (`REPORTING_ACCESS_SECRET`): only `/generate` and `/reports` — for your website/Java server.

### Switching areas off per instance

`REPORTING_ENABLED_AREAS` decides which areas this instance serves (`runner`, `admin`, `designer`, `docs`).
A switched-off area answers `404`, as if it did not exist. `/generate`, `/reports` and `/health` are always on.

| Instance | Setting |
|---|---|
| Internal all-in-one | `REPORTING_ENABLED_AREAS=runner,admin,designer` |
| Public reporting only (website calls `/generate`) | `REPORTING_ENABLED_AREAS=runner` |
| Designers' instance (no data-source or log access at all) | `REPORTING_ENABLED_AREAS=designer` |

### Restricting management paths to your network

Signed out, `/admin` answers `404` exactly like an address that does not exist (no sign-in page, no "no access"),
so someone trying addresses learns nothing. Administrators sign in on `/` and open Admin from their menu; a
signed-in colleague without the Admin right still sees "No access" (403).

`REPORTING_ADMIN_ALLOWED_IPS=10.0.0.0/8,192.168.1.0/24` lets only those addresses open `/admin`,
`/designer` and `/api/admin/*` (others get `403`). Behind a reverse proxy, either let uvicorn read the
real client IP (it trusts `X-Forwarded-For` from `127.0.0.1` by default), or set
`REPORTING_TRUSTED_PROXIES` to the proxy's address.

You can also enforce the same rules in the reverse proxy. nginx example:

```nginx
server {
    listen 443 ssl;
    server_name reports.example.com;

    # management: office network only
    location ~ ^/(admin|designer|api/admin/) {
        allow 10.0.0.0/8;
        deny all;
        proxy_pass http://127.0.0.1:8000;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    }
    # API docs: not in production
    location ~ ^/(docs|redoc|openapi.json) { deny all; }

    # everything else: runner, /reports, /generate, /health
    location / {
        proxy_pass http://127.0.0.1:8000;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_read_timeout 120s;
    }
}
```

## 2. Server checklist

1. **Python 3.11+** and `pip install -r requirements.txt`.
2. **Build the designer** once (it is already built into `ui/app`; one React build serves /designer, /server and /admin; rebuild after changing `frontend/`):
   `cd frontend && npm ci && npm run build`.
3. **Data folder**: set `REPORTING_DATA_DIR` to a persistent, writable folder (not inside the code folder
   if the code is replaced on deploy). It holds reports, folders, data adapters, `private_secrets.json`
   (MongoDB URLs), logs and the run history. Back it up.
4. **Move your reports**: copy `data/reports/`, `data/folders.json` and `data/connections.json` to the
   server's data folder. Re-enter each data adapter's MongoDB URL on `/admin → Data sources` (or copy
   `data/private_secrets.json` over a secure channel). Never commit `private_secrets.json` or `.env`.
5. **Secrets** in the server's environment (not in files in the code folder):
   `REPORTING_ADMIN_TOKEN`, `REPORTING_DESIGNER_TOKEN` (optional), `REPORTING_ACCESS_SECRET`.
   Generate each with `python -c "import secrets; print(secrets.token_urlsafe(48))"`.
   **The Admin checklist in one step:** `python tools/harden_env.py --https` adds whatever is missing to `.env`:
   `REPORTING_SECRETS_KEY` (data source passwords are encrypted at the next start; keep a copy of the key),
   `REPORTING_SESSION_SECRET`, `REPORTING_ENABLED_AREAS` without `docs`, and with `--https` secure cookies + HSTS.
   It never changes a value that is there, never prints a secret, and keeps the old file as `.env.before-harden-<time>`.
   `--check` only lists what is missing. Storage is switched in **Admin → System database** (it copies the data
   first). For e-mail, use your mail server's `SMTP_*`; to try schedules without one, `--test-mailbox` points them at
   `python tools/test_mailbox.py`, which saves every mail as an `.eml` file on this PC. Restart the service afterwards.
6. **Accounts and rights**: run `python -m backend.app.setup` on the server (an admin for 24 hours), sign in at `/login` with it, then create
   one or more **super admins** in Admin → Users & rights (the first one removes the setup admin at once). Give every other account only the rights it needs:
   Admin, Designer, Report Server, Analytics, Run reports. Pages and APIs check these rights; the admin token is
   for automation only and is never handed to a browser.
7. **Start with one worker**:
   `python -m uvicorn backend.app.main:app --host 127.0.0.1 --port 8000 --workers 1`
   Saved reports and data adapters are cached inside the process; several workers would not see each
   other's changes. Put nginx/IIS in front for HTTPS.
8. **Check**: `GET /health` → `{"status": "ok", ...}`; sign in at `/login`, open `/admin`; check the Logs tab.
9. **Client websites** (run reports by URL): create one key per website in Admin → API keys (limit it to
   folders and the website server's IP). The website's server calls
   `GET /generate/<ID>.pdf?Param=…` with `X-API-Key: mrk_…`, or `POST /api/v1/links` for a short-lived signed URL
   to give a browser. The key must never be put in a web page.

On Windows, run the start command as a service (for example with NSSM or the Task Scheduler "at startup").
A `Dockerfile` is included: mount a volume at `/data` and pass the secrets as environment variables:

```bash
docker build -t analysis .
docker run -d -p 8000:8000 -v analysis-data:/data -e REPORTING_ADMIN_TOKEN=... -e REPORTING_SECRETS_KEY=... -e REPORTING_ENABLED_AREAS=runner,admin,designer,server,analytics analysis
```


## 3. Repository folders and data adapters

`/admin` (Reports library) and `/designer` (Server tab) show one repository tree: **Data adapters** at the top level, then folders inside folders (for example
`cascade / KMBLGL / Data Source`, `Reports`, `Images`). A data adapter can be saved at the top level or inside
any folder, and moved later without re-entering its URL (`PUT /api/admin/connections/<id>/folder`, admin
token). The folder only organises the adapter; its ID stays unique on the server, and a report on the
Server can use any of the Server's data sources wherever it is. A folder that still holds reports, adapters or subfolders cannot be deleted.

**Each part has its own data sources.** A data source has an `area` (`designer`, `server`, `analytics` or `query`) and works
only there; the right for that part connects and changes it (Analytics needs the Designer right too), the Admin right covers
all (`/admin → Data sources`, or the connect buttons of each part and of Home).

* Publishing (Designer → Server) asks which of the Server's data sources the report reads from, or connects the same database
  there as a separate one. The choice is remembered. Over the API: `POST …/publish {"connections": {"<designer id>": "<server id>"}}`;
  without it the remembered one, or one with exactly the same connection, is used, else the answer is 422.
* A server report opened in the Designer, and a query taken from Query to the Designer or Analytics, switch the same way.
* Data sources from before this rule (and those an administrator saves over the API without `area`) are **shared**: they work in
  every part. `/admin → Data sources` gives one to a single part, or splits it into one per part (published reports, drafts,
  datasets and saved queries keep working, each with the one of its own part).

No data adapter is preselected for Preview or Run: pick any one each time. The adapter saved on the report is
used only by `/generate` and `/ui`.

### Advanced Connection Options (TLS certificates, SSH tunnel)

The Data Adapter Wizard has an **Advanced Connection Options** box under the connection fields.

* **MongoDB**: tabs General (mongodb / mongodb+srv, one or more hosts, Direct Connection), Authentication (None,
  Username/Password with the authentication database and SCRAM mechanism, X.509, LDAP), TLS/SSL (on / off, CA file,
  client certificate and key, key password, allow invalid host names / certificates), Proxy/SSH, In-Use Encryption and
  Advanced (read preference, replica set, default database, app name, timeouts, pool size, any other URL option). The
  tabs and the URL field are the same thing: a change in one shows in the other.
* **PostgreSQL, MySQL, MariaDB**: TLS/SSL files (CA, client certificate, client key), Proxy/SSH and Advanced (extra URL
  options such as `application_name`). **SQL Server, Oracle, ClickHouse, Redis, Elasticsearch**: Proxy/SSH (Redis also
  takes TLS files).
* **Certificate files** are PEM text files of at most 64 KB. They are saved encrypted with the URL in the private
  settings, and written to a private temporary folder (removed when the service stops) only when a connection opens.
* **SSH tunnel**: password or private key (OpenSSH / PEM: RSA, ECDSA, Ed25519, with its passphrase). The first **Test**
  shows the SSH server's host key fingerprint (`SHA256:…`); check it with the server's administrator
  (`ssh-keygen -lf /etc/ssh/ssh_host_ed25519_key.pub`) and press **Trust this host key**. A changed host key stops the
  connection. The database host and port are reached from the SSH server; the tunnel listens on `127.0.0.1` of this
  service only and is shared by all reports on that adapter. A MongoDB adapter through a tunnel uses one server
  (`mongodb://`, Direct Connection); `mongodb+srv://` cannot go through a tunnel. With PostgreSQL `verify-full` the
  host name check fails through a tunnel: use `require`.
* Saved secrets are never shown again. On edit, leave the SSH password empty to keep the saved one (same server and
  user); a saved certificate file stays until it is removed or replaced.
* **Not available without an extra package** (ask before installing): Kerberos (GSSAPI), AWS IAM sign-in and In-Use
  Encryption for MongoDB, and a SOCKS5 proxy (the MongoDB driver has none: use the SSH tunnel).

Over the API, `POST /api/data-sources` and `POST /api/data-sources/test` take `options`:
`{"files": {"ca": {"name": "ca.pem", "data": "<base64>"}, "cert": …, "key": …}, "ssh": {"host", "port", "user", "auth":
"password" | "key", "password" | "privateKey", "passphrase", "hostKey"}}`. A file set to `null` is removed, `"ssh": null`
removes the tunnel, and a missing key keeps what is saved. A test against an SSH server that is not trusted yet answers
`{"status": "hostKey", "fingerprint": "SHA256:…"}`. The list (`GET /api/data-sources`) shows the file names and the SSH
server under `options`, never a secret.

### Driver versions and updates

Nothing updates by itself. The Docker image installs exactly the versions in `constraints.txt`. Once a month GitHub
(`.github/dependabot.yml`) opens pull requests with newer versions of the drivers, the web packages, the base images and
the CI actions; CI tests each one with those exact versions, and a person merges it when it is green.

### Hyperlinks in reports and dashboards

* **Designer**: a Text Field, Static Text or Image has a **Hyperlink** tab: a web address, an e-mail address or another
  report (drill-down) with the values sent to its parameters. The address may hold `$F{…}` / `$P{…}` or be a formula
  (`=…`). Links are clickable in the PDF and in the Excel cells (with a tooltip); CSV has none. Only `http://`,
  `https://` and `mailto:` links are made (`www.` gets https); a record with a bad value gets no link.
* A report link opens `/generate/<ID>.pdf?<parameters>&View=inline` (the PDF shows in the browser; Excel and CSV
  download). The reader signs in and needs the right to run that report. The address of this service comes from
  `REPORTING_PUBLIC_URL`, else from the address the report was run on; set it when reports are e-mailed by schedules.
* `.jrxml` import and export keep `hyperlinkType="Reference"` (web / `mailto:`) and `ReportExecution` (`_report` and
  its parameters); other kinds (local anchors and pages) are reported as not converted.
* **Analytics**: a table visual has **Links**: the values of a column open a web address (`{Field}` puts a value of the
  same row in it), an e-mail, a report (PDF, the value goes to one of its parameters) or another dashboard filtered by
  that value (`/analytics#dash/<id>?Column=Value`; the dashboard shows *Opened for: Column = value*, × shows all).

## 4. Logs

* **Service log**: `<REPORTING_DATA_DIR>/logs/service.log`, rotated at 5 MB, 5 old files kept
  (`REPORTING_LOG_FILE`, `REPORTING_LOG_MAX_BYTES`, `REPORTING_LOG_BACKUPS`). One line per request
  (method, path, status, time, client IP) plus warnings and errors with tracebacks. Query strings,
  headers, tokens and MongoDB URLs are never written.
* **Report run history**: `<REPORTING_DATA_DIR>/audit/report-executions.jsonl` — every `/generate` and
  every Run from `/admin` or `/designer`: report, format, parameters, rows, duration, data adapter, status, error.
* **Viewing**: `/admin → Logs` (admin token only) shows both, with level filter, search, auto-refresh
  and download. The same data is at `GET /api/admin/logs`, `/api/admin/logs/download` and `/api/admin/audit`.
* Set `REPORTING_LOG_TO_FILE=false` when the platform collects stdout instead (the console log is unchanged).

## 4a. Monitoring and alerts

**Admin → Monitoring** shows, for the instance you are on: the alerts that are firing, the system database check,
memory, report places, the report runs of the last 15 minutes per channel (runs, failed, median, 95%, slowest), the
schedule e-mails and deliveries that were not sent, the rules and the alert history. **Check now** runs the checks at
once; **Send test alert** checks that e-mail and webhook arrive.

**Alerts.** Every 60 s (`REPORTING_ALERT_CHECK_SECONDS`) each instance checks its system database and these rules over
the last 15 minutes (`REPORTING_ALERT_WINDOW_MINUTES`). A number of `0` switches a rule off.

| Alert | Fires when | Setting (default) |
|---|---|---|
| `schedule_failed` (critical) | scheduled runs failed, or their e-mail / delivery was not sent | `REPORTING_ALERT_SCHEDULE_FAILURES` (1) |
| `refresh_failed` | dataset refreshes (analytics imports) failed | `REPORTING_ALERT_REFRESH_FAILURES` (1) |
| `source_failing` | runs on one data source failed (the source does not answer, wrong password…) | `REPORTING_ALERT_SOURCE_FAILURES` (3) |
| `system_db_down` (critical) | system database checks failed in a row | `REPORTING_ALERT_DB_FAILURES` (2) |
| `memory_high` | memory of the process, % of the limit (container limit, `REPORTING_MEMORY_LIMIT_MB`, else the machine) | `REPORTING_ALERT_MEMORY_PERCENT` (85) |
| `reports_slow` | 95% of the reports people wait for take longer than this many seconds (at least 5 runs) | `REPORTING_ALERT_REPORT_P95_SECONDS` (60), `REPORTING_ALERT_REPORT_MIN_RUNS` (5) |
| `reports_failing` | this % of the reports people wait for failed (at least 10 runs) | `REPORTING_ALERT_ERROR_PERCENT` (25), `REPORTING_ALERT_ERROR_MIN_RUNS` (10) |
| `server_busy` | requests turned away because all report places were taken, since the last check | `REPORTING_ALERT_BUSY_REJECTIONS` (10) |
| `secret_changed` | a secret setting (session secret, secrets key, admin token…) differs from this server's previous start; 24 hours | — (Admin → Deployment record) |
| `queue_backlog` | background runs have waited more than 10 minutes for a worker | — (Admin → Capacity: add a worker or raise `REPORTING_JOB_WORKERS`) |
| `instance_gone` | an instance stopped without a clean stop in the last 30 minutes (its unfinished work is marked failed) | `REPORTING_HEARTBEAT_SECONDS` (10) |

A firing alert goes to the service log, the audit trail (`alert.firing`, `alert.resolved`), the e-mail addresses in
`REPORTING_ALERT_EMAIL` (needs `SMTP_HOST` / `SMTP_FROM`) and `REPORTING_ALERT_WEBHOOK_URL` (a POST with JSON:
`alert`, `state`, `severity`, `summary`, `detail`, `instance`, `version`, `at`, and `text` for chat tools' incoming
webhooks). It is sent again every 60 minutes while it stays true (`REPORTING_ALERT_REPEAT_MINUTES`) and once when it
is resolved. `REPORTING_ALERTS=off` stops the checks (metrics are still collected). `REPORTING_INSTANCE_NAME` names the
instance in alerts (default: the host name).

**Metrics for a collector.** `GET /metrics` gives the same numbers in the Prometheus text format. Set
`REPORTING_METRICS_TOKEN` and let the collector send `Authorization: Bearer <token>` (an admin's sign-in or the admin
token also work; anyone else gets 401). Scrape every instance: each counts what it did itself.

| Metric | |
|---|---|
| `reporting_report_runs_total{channel,status}` | report runs: runner, server, designer-preview, designer-run, schedule, api, signed-link, embed, analytics |
| `reporting_report_duration_seconds{channel}` | histogram (0.1 s … 300 s) of how long runs took |
| `reporting_schedule_failures_total`, `reporting_schedule_unsent_total{kind}` | failed scheduled runs; e-mails / deliveries not sent |
| `reporting_refresh_failures_total` | failed dataset refreshes |
| `reporting_system_db_up`, `reporting_system_db_check_seconds`, `reporting_system_db_check_failures_total` | the system database check |
| `reporting_process_memory_bytes`, `reporting_memory_limit_bytes` | memory |
| `reporting_report_places{state}`, `reporting_report_rejected_total{reason}` | report places: limit, running, waiting; turned away |
| `reporting_alert_firing{alert,severity}` | 1 for each firing alert |
| `reporting_info{version}`, `reporting_uptime_seconds` | |

Example rule for the collector: `increase(reporting_schedule_failures_total[15m]) > 0`, or
`histogram_quantile(0.95, sum by (le) (rate(reporting_report_duration_seconds_bucket{channel="api"}[10m]))) > 30`.
The numbers start at zero when a process starts; the run log (Admin → Logs) keeps every run.

## 4b. Performance: baselines, targets and what to change

`python tools/perf_baseline.py` measures the service on a throwaway copy of itself (its own data folder, a generated
SQLite data source; nothing of yours is touched) and checks the numbers against `tools/perf_targets.json`:

| Part | What is measured | Target (profile quick) |
|---|---|---|
| Big exports (background job) | 200 000 records as CSV, 50 000 as Excel: seconds until the file is ready; memory growth | ≤ 20 s / ≤ 45 s; ≤ 120 / 200 MB |
| Runs while the caller waits | 10 000 records as CSV / Excel, a designed PDF of 2 000 records (median of 3) | ≤ 2 s / ≤ 6 s / ≤ 15 s |
| Callers at once | 1, 4, 8, 16 callers running a 1 000-record CSV for 12 s each | p95 ≤ 1 / 2 / 3 / 6 s; no errors |
| Light requests under load | the report list while the callers run | p95 ≤ 1 s |

`--profile full` uses 1 000 000 records and up to 64 callers. **Release checks** runs the quick profile on a GitHub
runner and fails on a missed target; the table is on the run page and in the *performance-baseline* file. The data
source is a local file, so the numbers are the service's own work (reading, rendering, files, queueing), not a remote
database's speed. On the PC where the targets were set, the same code took between 1 and 7 times its best time from
run to run (other programs, the virus scanner reading the new files), so the time limits are wide: they catch a real
slow-down, not that noise. Memory growth and errors are strict. Compare runs on the same kind of machine, and change a
target only with the reason.

**What the measurements showed** (16-CPU PC, one process, 30 November 2026):

* **Exports are streamed.** Memory grows little however many records: 200 000 CSV records +6 to +16 MB, 1 000 000
  +16 to +62 MB. The file is written to disk while the records are read and sent from disk in pieces. 1 000 000 CSV
  records (62 MB) were ready in 13–14 s; 200 000 Excel records in about 25 s.
* **Excel costs about five to ten times CSV per record** (CSV 70 000–100 000 records a second, Excel 8 000–12 000). For
  hundreds of thousands of records offer CSV; keep Excel for what people open in Excel.
* **One process does Python work one piece at a time.** For short reports whose time is spent in the service (rows,
  CSV, PDF), more report places *in one process* lower the total: 16 callers made 59 runs a second with 1 place, 43
  with 2, 34 with 4 and 22 with 8. For reports that mostly wait for a remote database, places overlap that waiting
  and help — so `REPORT_MAX_CONCURRENT` depends on where the time goes.
* **More processes scale.** The same 16 callers with 4 processes (`--workers 4`, MongoDB as the system database): 135
  runs a second, p95 0.15 s, no errors. Several processes need a database server for the service's own data, not
  files or SQLite (one writer).
* Light requests (lists, pages) stay quick while reports run: p95 below 0.05 s with 16 callers.

**What to change**

| You see | Change |
|---|---|
| Many short reports at once, CPU of one core full, the others idle | more processes (`--workers N`, or more instances behind the load balancer) with a database for the system data; per process 2–4 report places |
| Reports wait for a slow database, the service's CPU is low | more report places (`REPORT_MAX_CONCURRENT`, Admin → Limits) |
| `server_busy` alerts / 503 answers | more places or processes; or `X-Deliver: later` / background jobs for big reports |
| Big Excel files are slow | CSV for big extracts; background jobs (`/api/v1/reports/{id}/jobs`) so nobody waits |

Found and fixed while measuring: instances or workers that started together on a new database could stop with
"table already exists" (the schema steps now wait for each other); a failure to note an API key's last use no longer
fails the report request; private files are written through a temporary file of their own process.

## 5. Connecting from a Java / Grizzly application

Grizzly is an HTTP server. There are two ways to use this service from it.

### A. Your Java app shows its own screens and calls `/generate` (recommended)

Your Java server asks this service for the file and passes it to the user's browser. The browser never
sees a token. Add the logged-in user as `GeneratedBy` so the run history shows who asked.

```java
// Server-to-server: X-Report-Token header
HttpClient http = HttpClient.newHttpClient();
String query = "StartDate=2025-10-01&EndDate=2025-10-31&GeneratedBy=" + URLEncoder.encode(userName, UTF_8);
HttpRequest request = HttpRequest.newBuilder(URI.create("http://reports-host:8000/generate/CUU_TSQ_Performance.pdf?" + query))
        .header("X-Report-Token", System.getenv("REPORTING_ACCESS_SECRET"))
        .GET().build();
HttpResponse<byte[]> response = http.send(request, HttpResponse.BodyHandlers.ofByteArray());
// response.statusCode() == 200 -> write response.body() to the user with Content-Type application/pdf
```

Or give the browser a **signed link** that expires (the browser downloads directly from this service):

```java
String path = "/generate/CUU_TSQ_Performance.pdf";
long expires = Instant.now().getEpochSecond() + 300;               // valid 5 minutes (max REPORTING_SIGNED_LINK_MAX_SECONDS)
String query = "StartDate=2025-10-01&EndDate=2025-10-31&Expires=" + expires;
Mac mac = Mac.getInstance("HmacSHA256");
mac.init(new SecretKeySpec(System.getenv("REPORTING_ACCESS_SECRET").getBytes(UTF_8), "HmacSHA256"));
String signature = HexFormat.of().formatHex(mac.doFinal((path + "?" + query).getBytes(UTF_8)));
String link = "https://reports.example.com" + path + "?" + query + "&Signature=" + signature;
```

The signature covers the path and the query exactly as sent, with `Signature` last.

### B. Show the ready-made `/ui` runner page inside your Java app

A browser has to load `/ui` itself, so Grizzly must pass those requests on (reverse proxy) and add the
report token on the server side, after your own login check. The runner page then works without any token
in the browser. Forward only the runner paths: `/ui`, `/assets/*`, `/reports`, `/reports/*`, `/generate/*`.

```java
/** Grizzly handler that forwards the runner page to the reporting service for logged-in users. */
public class ReportsProxy extends HttpHandler {
    private final HttpClient http = HttpClient.newHttpClient();
    private final String upstream = "http://127.0.0.1:8000";
    private final String reportToken = System.getenv("REPORTING_ACCESS_SECRET");

    @Override
    public void service(Request request, Response response) throws Exception {
        Session session = request.getSession(false);
        if (session == null || session.getAttribute("user") == null) { response.sendError(401); return; }  // your login
        String path = request.getRequestURI();
        boolean allowed = path.equals("/ui") || path.startsWith("/assets/") || path.equals("/reports")
                || path.startsWith("/reports/") || path.startsWith("/generate/");
        if (!allowed) { response.sendError(404); return; }
        String query = request.getQueryString();
        HttpRequest upstreamRequest = HttpRequest.newBuilder(URI.create(upstream + path + (query == null ? "" : "?" + query)))
                .header("X-Report-Token", reportToken).GET().build();
        HttpResponse<InputStream> answer = http.send(upstreamRequest, HttpResponse.BodyHandlers.ofInputStream());
        response.setStatus(answer.statusCode());
        answer.headers().firstValue("content-type").ifPresent(response::setContentType);
        answer.headers().firstValue("content-disposition").ifPresent(value -> response.setHeader("Content-Disposition", value));
        try (InputStream in = answer.body(); OutputStream out = response.getOutputStream()) { in.transferTo(out); }
    }
}

// registration
server.getServerConfiguration().addHttpHandler(new ReportsProxy(), "/ui", "/assets/*", "/reports", "/reports/*", "/generate/*");
```

Prefer a per-website **API key** over the shared report token: create it in Admin → API keys (limit it to the
folders the website may run and to the Grizzly server's IP) and send `.header("X-API-Key", apiKey)` instead of
`X-Report-Token`. Disabling the key cuts that website off at once, and its runs are logged under the key's name.
The proxied `/ui` page opens for the website's visitors because the proxy adds the key; on the reporting
server itself `/ui` needs a signed-in user with the Run reports right.

With this setup, run the reporting service with `REPORTING_ENABLED_AREAS=runner` on an address only Grizzly
can reach (for example `127.0.0.1:8000`), and keep `/admin` and `/designer` on a separate internal instance.
If your pages are on the same domain behind nginx, you can also link to `/ui` or show it in an `<iframe>`.

These Java snippets are examples for your Grizzly code and were not compiled here (no JDK on this machine).

## 6. Public API v1 (for client websites and other systems)

### How API keys work

An API key lets **another system** (a client website's server, a Java/Grizzly app, an ETL job) run reports without a
person signing in. People use `/login`; systems use keys.

1. **Create**: every key belongs to a **user** (its owner). A user makes their own keys in *their name → My API
   keys*; Admin sees and controls every key in **Admin → API keys** and may make one for any user. Give it a name (the
   website), and limit it:
   * **Owner**: the key can do no more than its owner. It sees only the folders the owner may run (folder permissions
     included), and a scope needs the owner's right. When the owner is disabled or deleted, the key stops (`401`).
   * **Scopes**: what the key may call. `reports` (run reports: `/generate`, `/api/v1/reports`, jobs; needs *runner*),
     `links` (signed links and embed tokens; *runner*), `analytics` (`/api/v1/analytics/…`; *analytics*), `flows`
     (`/api/v1/flows/{id}/trigger`; *admin*), `mcp` (`/mcp`; *ai*). A call outside its scopes → `403`. Keys made before
     scopes, and keys made with the admin token without an owner, keep every scope until Admin changes them.
   * **Folders**: the key can only see and run reports in those folders (and their subfolders); everything else answers 404.
   * **Allowed IPs**: only requests from the website server's address (or network, e.g. `10.20.0.0/24`) are accepted.
   * **Expires**: optional end date; seven days before it, the owner and `REPORTING_ALERT_EMAIL` get one e-mail (needs
     the mail settings). **Webhook URL**; **Embedding** websites.
   * **Requests per minute** and **calls per day** (daily quota, counted per UTC day): set by Admin only.
2. **Copy once**: the key looks like `mrk_<12-hex id>_<secret>`. It is shown **only once**. The server stores only the
   SHA-256 of the secret, so nobody (not even an admin or someone with the database) can read it back. Lost it? Rotate it.
3. **Use**: the website's **server** sends it on every call, `X-API-Key: mrk_…` (or `Authorization: Bearer mrk_…`).
   The key must never be put in a web page, JavaScript or a mobile app. For a browser, the server asks for a
   short-lived signed link (`POST /api/v1/links`) or an embed token (`POST /api/v1/embed-tokens`) and gives that out.
4. **Each call is checked**: key exists → not disabled → not expired → owner still active → caller's IP allowed →
   scope (`403`) → under its rate limit and daily quota (`429` with `Retry-After`) → report is in its folders and the
   owner's (`404`) → a free report place (`429`/`503`, see "Large reports and many users"). Signed links carry the
   key's id, so disabling or expiring the key (or taking away its `links` scope) also stops its links.
5. **Audit and usage**: every run is logged with the key's name as actor (and `onBehalfOf`, the website's own user);
   creating, changing, rotating and deleting keys are in the audit trail. **Usage** on each key shows calls per day for
   30 days (errors and `429`s apart), the last address, the busiest addresses and endpoints, and today's count
   against the quota.
6. **Rotate**: *Rotate* gives a new secret with the same id, folders and scopes. The old secret keeps working for the
   grace period you choose (0 to 168 hours); put the new key on the website server before it ends.

The signed links of keys are signed with `REPORTING_SESSION_SECRET` (or, when it is not set, a value derived from
`REPORTING_ADMIN_TOKEN`). Changing that secret makes every link already given out invalid; keys themselves keep working.

### Calls

Create one API key per website in **Admin → API keys** (limit it to folders and the website server's IP; optional
webhook URL and requests per minute). The key stays on the website's server: `X-API-Key: mrk_…`.

| Call | What it does |
|---|---|
| `GET /api/v1/whoami` | Checks the key: name, folders, rate limit |
| `GET /api/v1/reports`, `GET /api/v1/reports/{id}` | Reports the key may run, with their parameters (type, required, allowed values) |
| `POST /api/v1/reports/{id}/run` | Runs now: `{"format": "pdf", "parameters": {"Identifier": "123"}, "onBehalfOf": "ali"}` → the file |
| `POST /api/v1/reports/{id}/data` | The records as JSON: `{"parameters": {…}, "limit": 100, "offset": 0}` → `{"columns", "rows", "total", "more"}` |
| `POST /api/v1/reports/{id}/jobs` | Runs in the background (202 + `Location`); at most 5 waiting/running per key |
| `GET /api/v1/jobs/{id}`, `GET /api/v1/jobs/{id}/file` | Status, then the file |
| `POST /api/v1/links` | A short-lived signed URL for a browser (parameters cannot be changed) |
| `GET /api/v1/openapi.json` | This API as OpenAPI 3 (always on; needs `X-API-Key` or a sign-in) |
| `GET /api/v1/analytics/datasets` | Analytics datasets in the key's folders: columns, status, record count |
| `GET /api/v1/analytics/dashboards`, `GET /api/v1/analytics/dashboards/{id}` | Dashboards in the key's folders, with their tiles (visual definitions) to draw them in your own page |
| `POST /api/v1/analytics/query` | One visual: `{"dataset", "groupBy": [{"column", "bucket"}], "values": [{"column", "agg"}], "filters": […]}` → `{"columns", "rows"}` |
| `POST /api/v1/analytics/datasets/{id}/refresh` | Import the dataset again now (202; runs in the background) |

* **Webhook**: when a background job of the key finishes, its webhook URL gets `POST` `{"event": "job.finished",
  "job": {…, "downloadUrl"}}` with `X-Reporting-Timestamp` and `X-Reporting-Signature: sha256=HMAC(secret,
  "<timestamp>.<body>")`. The secret is shown once in Admin. Internal addresses are refused unless
  `REPORTING_WEBHOOK_ALLOW_PRIVATE=true`; redirects are not followed.
* **Rate limit**: `REPORTING_API_RATE_PER_MINUTE` (default 120, `0` = off) or per key; over it → `429` with `Retry-After`.
  The **daily quota** of a key is counted where the rate limit is (Redis or the system database, table
  `rs_rate_days`); over it → `429` until midnight UTC.
* **Several instances**: set `REPORTING_RATE_STORE` to Redis (`redis://…`) or `db` so every instance counts the same
  calls. Redis uses its own clock, so instances whose clocks differ still agree; with `db`, keep the servers' clocks in
  sync (NTP). If the store stops answering, `REPORTING_RATE_STORE_DOWN` decides: `local` (default) lets each instance
  count alone with its share of the limit (`limit / REPORTING_INSTANCES`), `closed` refuses every API-key call (`429`,
  try again in 30 s) until it answers. Either way Admin → Monitoring shows the alert `rate_store_down`.
* Every call is in the run log (channel `api`, actor = the key's name, `onBehalfOf` = the website's own user).
* **Postman**: `postman/` has a collection for every endpoint and how to run it (see `postman/README.md`).

## 7. Embedding: a report inside the client website's page

1. **Admin → API keys → Embedding**: list the websites that may show reports for that key
   (`https://portal.example.com`; scheme, host and port only).
2. The website's **server** asks for a token for each page view (the API key never goes to a browser):
   `POST /api/v1/embed-tokens` with `X-API-Key` and `{"report": "KFS_FAL", "parameters": {"Identifier": "123"},
   "onBehalfOf": "customer-42", "expiresInSeconds": 900}` → `{"token": "emb_…"}`. The given parameters are
   **fixed**: the viewer shows them locked and ignores other values for them. Tokens live 1 minute to 1 hour.
3. The page shows it:

   ```html
   <script src="https://reports.example.com/assets/embed/sdk.js"></script>
   <mrs-report token="emb_…"></mrs-report>
   ```

   (or an `<iframe src="https://reports.example.com/embed/view?token=emb_…">`). The viewer shows the open parameters,
   a preview (first 200 rows), the PDF inline and Excel/CSV downloads; the frame follows its content's height.
   Events on the element: `mrs-ready`, `mrs-ran`, `mrs-error`; methods `run("pdf")`, `preview()`, `setToken(…)`.
   A complete example page: `tools/embed/example.html`.

### A dashboard in the website's page

Analytics → **Embed in a website** shows these steps with the code for the chosen dashboard. The website's server asks
`POST /api/v1/embed-tokens` with `{"dashboard": "dash_…", "expiresInSeconds": 3600}` (optional fixed
`"filters": [{"column": "Branch", "op": "in", "values": ["LHR"]}]`; name the `dataset` too when the dashboard uses
several), and the page shows it:

```html
<script src="https://reports.example.com/assets/embed/sdk.js"></script>
<mrs-dashboard token-url="/dashboard-token" refresh="60" theme="light" height="640"></mrs-dashboard>
```

`token-url` is an address of the website that answers the token; it is asked again before a token ends. `refresh` is
in seconds (0 = never, at least 10); it asks the dataset again, while new records come with the dataset's own import
schedule. Without `height` the frame follows its content. Events: `mrs-ready`, `mrs-error`; methods `reload()`,
`setToken(…)`.

Safety: the viewer page may only be framed by the listed websites (`Content-Security-Policy: frame-ancestors …`;
every other page of the service stays unframeable). Each use checks the key again (enabled, not expired, folders,
requests per minute); changing or deleting the key ends its embedded reports at once. Every preview and download
is in the run log with channel `embed`, the key's name and `onBehalfOf`; issuing a token is in the audit trail.

## Docker

The image is built from a clean checkout; it builds the React pages itself and contains **no** `data/`
(reports, adapters, users, secrets and analytics datasets live on the `/data` volume). `.dockerignore` keeps
`.env`, `data/`, tests, tools and caches out of the build.

```bash
docker build -t analysis .
docker run -d --name analysis -p 8000:8000 -v analysis-data:/data --env-file .env analysis
```

Or a published release, with nothing to build: `ghcr.io/mubashir-anwar/analysis:<version>` (how it is made: [docs/CI_CD.md](docs/CI_CD.md)).
The licences are in the image, in `/app` (`LICENSE`, `COMMERCIAL_LICENSE.md`, `THIRD_PARTY_LICENSES.md`).

* The `default` data adapter comes from `MONGODB_URI` / `MONGODB_DATABASE`; add more on `/admin → Data sources`.
* The packages are exactly the tested versions (`constraints.txt`; the ranges are in `requirements.txt`).
* The image carries Noto Naskh Arabic, so Urdu / Arabic text prints in a PDF even when the report's font has no such
  letters. Fonts uploaded in Admin (e.g. Noto Nastaliq Urdu) come first; `REPORT_RTL_FONT_PATH` sets another one.
* The service runs as user 10001. A volume made by an older image may belong to root: once,
  `docker run --rm -u 0 -v analysis-data:/data analysis chown -R 10001 /data`.
* The container's health check only tests that the process answers (`backend/app/healthcheck.py`). Use the JSON of
  `GET /health` (status `ok` / `unavailable`) for readiness and alerting about MongoDB.
* `GET /ready` answers 200 when the storage works (files or a database) — use it for the load balancer.
* With `REPORTING_STORAGE=files`, or SQLite as the system database, keep one instance and `--workers 1` (one writer
  at a time). For several instances or workers use a database server (below): the one the client already runs.
  Instances and workers may start at the same moment, also on a new or older database: the schema steps wait for
  each other.

## Where the service keeps its own data: files, any SQL database or MongoDB

The service's own data (reports, drafts, folders, users and rights, API keys, versions, schedules, outputs, the
**run log** and the **audit trail**) can live in whichever database the client already has. Report data adapters
are separate: they only read the client's business data.

| `REPORTING_STORAGE` | `REPORTING_STORAGE_URL` | Notes |
|---|---|---|
| `files` (default) | — | The data folder. One instance. |
| `sql` | `sqlserver://user:pw@host:1433/reporting` | SQL Server 2016+ |
| `sql` | `oracle://REPORTING:pw@host:1521/?service_name=ORCLPDB1&schema=REPORTING` | Oracle 12c+; the tables go into the schema (user) `REPORTING` |
| `sql` | `mysql://user:pw@host:3306/reporting` | MySQL 8 / MariaDB |
| `sql` | `postgresql://user:pw@host:5432/reporting` | PostgreSQL 12+ |
| `mongodb` | `mongodb://user:pw@host:27017/reporting_system` (or `mongodb+srv://…/db`) | MongoDB 5+; a single server is enough |
| `postgresql` | `postgresql://…` | The older PostgreSQL tables (`reporting_documents`); still supported |

The service gets **a database of its own** (default name `reporting`), so the tables have plain names without a
prefix: `users`, `user_rights`, `folders`, `server_reports`, `workspace_reports`, `schedules`, `runs`, `api_calls`,
`request_log`, `audit_events`, `secrets` and the others (schema v2). The service creates them at start-up and records
the schema version in `rs_schema_version` (later versions add numbered steps; nothing is ever dropped, and the
version 1 `rs_…` tables of an older installation are copied once and kept, so the previous version still works).
The database account needs to create tables/collections once, then read and write them. `/admin → Overview` shows
which storage is in use.

**Oracle:** a schema is a user, so the service's place is the schema `REPORTING`. A DBA creates it once:

```sql
CREATE USER REPORTING IDENTIFIED BY "a-long-password";
GRANT CREATE SESSION, CREATE TABLE TO REPORTING;
ALTER USER REPORTING QUOTA UNLIMITED ON USERS;
```

Connect as `REPORTING`. `schema=REPORTING` in the URL (the Admin form adds it) sets
`ALTER SESSION SET CURRENT_SCHEMA` on every connection, so the tables land in `REPORTING` even when another account
is used (that account then needs the rights to create and use tables in `REPORTING`).

What is kept (and what is not):

| Record | Where | Kept | Never kept |
|---|---|---|---|
| Report run: who, channel (runner, server, designer preview/run, schedule, API, signed link), report, data source, parameters, status, error, rows, duration, output size and SHA-256, client IP, the website's own user | `rs_report_runs` | every execution | report data rows; values of parameters marked **Sensitive** are stored masked (`42*********71`) |
| Published reports and designer drafts (folder, ID, title, data source, query language, the definition), folders, data adapters (no passwords) | `rs_reports`, `rs_drafts`, `rs_folders`, `rs_data_sources` | current state | data adapter URLs and passwords (they stay in the private secrets, encrypted with `REPORTING_SECRETS_KEY`) |
| Accounts, rights, API keys (hashes only), folder permissions, report versions and history, schedules and background/scheduled runs | `rs_users`, `rs_api_keys`, `rs_folder_permissions`, `rs_report_versions`, `rs_report_history`, `rs_job_schedules`, `rs_job_runs` | current state (versions: last 50 per report; history: last 200) | plain passwords or API keys |
| Analytics: datasets (adapter, query, column model, status, record count, file name), relationships, dashboards (tiles and filters), import history | `rs_analytics_datasets`, `rs_analytics_relationships`, `rs_analytics_dashboards`, `rs_analytics_refreshes` | current state (import history: last 200 per dataset) | the imported records themselves: those are Parquet files in `data/analytics` (or `REPORTING_ANALYTICS_DIR`) |
| Audit event: sign-ins (also failed), sign-outs, users and rights, API keys, publish, delete, move, upload, version restore, folder permissions, data sources, schedules | `rs_audit_events` | append-only, each with the hash of the one before (`/admin → Logs → Audit trail → Verify chain`) | passwords, tokens, API keys, database URLs; draft autosaves |

Moving an existing data folder into a database (one time; the folder is not changed, and running it twice copies
nothing twice):

```bash
REPORTING_DATA_DIR=./data python -m backend.app.storage.migrate --url sqlserver://user:pw@host:1433/reporting
```

Then start every instance with the `REPORTING_STORAGE` and `REPORTING_STORAGE_URL` it prints.

**From the Admin page (no command line):** a super admin opens **Admin → System database**, chooses SQL Server,
PostgreSQL, MySQL/MariaDB, Oracle, SQLite or MongoDB (fields or a pasted URL), presses **Test connection** (this
creates the `rs_…` tables/collections) and then **Use …**. Any direction works (files → SQL, SQL Server → MongoDB,
MongoDB → PostgreSQL…): the running service copies its data (documents, typed rows, run log, audit trail with its
hash chain) into the new database, writes `REPORTING_STORAGE` / `REPORTING_STORAGE_URL` into `.env` (the old file is
kept as `.env.before-storage-<time>`) and the change takes effect after a restart. The old database is not touched.
When the setting comes from the real environment (Docker, a Windows service), the page says so and the setting is
changed there instead. Every switch is in the audit trail (`storage.switched`).

## Upgrades: backup, resume and restore

**What happens on its own.** When a new version starts (or a schema step is still to run), the service first writes
a backup of the system database and only then changes anything:

1. Backup to `<data dir>/backups/upgrade-<time>-v<version>.zip`. A new, empty database gets none. If the backup cannot
   be written (disk full, folder not writable) the service stops before changing anything and says why.
2. The schema steps run one by one. Each step and its version number are saved together, and every step is written to
   the **upgrade log** (`rs_upgrade_log` table / collection; `records/upgrade-log.json` on files) as `running`, then
   `done` or `failed` with the error.
3. The data checks of the new version run (older documents into their tables, rights, secrets…). They are written so
   that running them again changes nothing.
4. The log gets `service <version> done`. The next start of the same version does nothing and takes no backup.

| Setting | Default | |
|---|---|---|
| `REPORTING_BACKUP_DIR` | `<data dir>/backups` | Where backups go. Put it on another disk for real safety. |
| `REPORTING_UPGRADE_BACKUP` | `auto` | `off`: upgrade without a backup (only when you have your own database backup). |
| `REPORTING_UPGRADE_BACKUPS_KEEP` | `5` | How many automatic upgrade backups stay. Backups made by hand are never removed. |

**If an upgrade fails or is cut off** (crash, power, database gone): nothing is lost and nothing has to be undone.

1. Read the reason: the service log, or `python -m backend.app.db.recovery status` (shows each part's schema version,
   the steps still to run and the upgrade log with the error).
2. Fix the cause (database space, rights to create tables, network) and **start the same new version again**. Steps
   that finished are kept; the failed one runs again from the start (a step that stopped half-way on MySQL or Oracle,
   where creating a table commits by itself, simply makes the missing tables). A `running` entry left by a stopped
   process is marked `interrupted`.
3. Only if you want to go back to the older version: stop every instance, restore the backup taken before the upgrade,
   then start the older version.

```bash
python -m backend.app.db.recovery status
python -m backend.app.db.recovery list                     # the backups, newest first
python -m backend.app.db.recovery verify data/backups/upgrade-20261127-101500-v0.3.0.zip
python -m backend.app.db.recovery restore data/backups/upgrade-20261127-101500-v0.3.0.zip --yes
python -m backend.app.db.recovery backup                   # a backup by hand (before a risky change)
```

In Docker: `docker compose exec reporting python -m backend.app.db.recovery status` (stop the other instances first
for `restore`). The commands read the same `.env` as the service.

**What a backup is.** One `.zip` with `manifest.json` (version, database type, schema version of each part, row
counts) and one file per table (SQL), per collection (MongoDB) or the data folder's files (files storage; `logs/` and
`backups/` are left out). Only the service's own tables are included, never other tables in the same database. Run
outputs are inside, so a backup can be large. Secrets stay encrypted with `REPORTING_SECRETS_KEY`: keep that key, and
keep backups as private as the database itself.

**What a restore does.** It checks the whole file first, then saves the current state as
`before-restore-<time>.zip` (unless `--no-safety-backup`), replaces every row of every table in the backup (on SQL in
one transaction: all of it or nothing), and removes the service's tables that a later step made. The database is then
exactly at the backup's schema version. A backup goes back into the same kind of database (PostgreSQL into
PostgreSQL…); to move to another kind use **Admin → System database**. A restore is written to the upgrade log.

**Rehearsed on every database.** `tests/test_migration_recovery.py` takes a version 1 database, backs it up, lets a
step fail half-way, resumes, restores the backup and upgrades again, on files, SQLite, PostgreSQL, MySQL, SQL Server,
Oracle and MongoDB (CI starts each of them). Before upgrading a production system you can rehearse the same way on a
copy: restore last night's database backup into a test database, point a test instance at it and start the new
version there first.

## Several instances: PostgreSQL storage, HTTPS and a load balancer (`deploy/`)

`deploy/docker-compose.yml` starts PostgreSQL (the service's own storage), a **worker** instance (background and
scheduled reports), two **web** instances (what people and API clients reach) and nginx (HTTPS, load balancing, 25 MB
uploads):

```bash
python deploy/make_env.py --url https://reports.example.com   # deploy/.env with random secrets; run again: values stay
mkdir -p deploy/certs                        # fullchain.pem + privkey.pem
docker compose -f deploy/docker-compose.yml --env-file deploy/.env up -d --build
# a published release instead of --build: ANALYSIS_IMAGE=ghcr.io/mubashir-anwar/analysis:<version> in deploy/.env, then
#   docker compose … pull   and   docker compose … up -d --no-build
# more people: more instances, nothing else changes (Admin → Capacity says how many)
docker compose -f deploy/docker-compose.yml --env-file deploy/.env up -d --scale web=14 --scale worker=4
```

### Many people at once: web and worker instances

Every instance runs the same image; `REPORTING_ROLE` says what it does:

| `REPORTING_ROLE` | Answers requests | Makes background / scheduled reports | Use |
|---|---|---|---|
| `all` (default) | yes | yes | one instance, or a few identical ones |
| `web` | yes | no: its runs wait in the shared queue | behind the load balancer |
| `worker` | yes, but keep it out of the load balancer (`/health` for the container check) | yes, and may hold the scheduler | next to the web instances |

What they share, so **the load balancer needs no sticky sessions** (`deploy/nginx.conf` uses `least_conn` and follows
every `web` replica through Docker's DNS):

* **Background runs** wait in a queue in the system database (`work_queue`). Each worker takes the oldest run when it
  has a free place (`REPORTING_JOB_WORKERS`, default 2, up to 8 per instance); taking a run deletes its queue row, and
  only one instance's delete succeeds, so a run is never made twice. Parameter values travel **sealed with
  `REPORTING_SECRETS_KEY`** (the same key on every instance). Without that key a run with sensitive (masked) values is
  made by the instance that queued it and its values never reach the database.
* **The scheduler** runs in one instance at a time: the one holding the `scheduler` lease in the system database
  (renewed every `REPORTING_SCHEDULER_POLL` seconds). When that instance stops, another worker takes it over within a
  minute. `REPORTING_SCHEDULER=off` keeps an instance from ever taking it; there is no need to switch it off by hand.
* **"Deliver later" downloads**: the ticket is a row in the system database (`delivery_tickets`) and the file is in
  `REPORTING_EXPORT_DIR`, so any web instance answers the status and gives the file.
* **Heartbeats**: every instance writes its row (`service_instances`) every `REPORTING_HEARTBEAT_SECONDS` (10): role,
  version, reports running and waiting, background runs, memory. An instance silent for three heartbeats (at least
  30 s) is taken as stopped: its unfinished runs and downloads are marked failed instead of waiting for ever, and
  Monitoring raises `instance_gone`.

**Admin → Capacity** shows every instance from its heartbeat (role, last seen, reports, background runs, downloads,
memory, whether it sees the same export folder as this one), the queue, which instance holds the scheduler, what needs
attention, and a **plan**: for a number of people active at once, how many web and worker instances, background
places, database connections and CPU for sign-ins. The plan uses the measurement below (about 75 active people per
web instance); check your own numbers with `tools/load_test.py` (several `--base` addresses, `--jobs` for the queue).

For **1 000+ people at once** the plan is about 14 web and 4 worker instances: on one big host with
`--scale web=14 --scale worker=4`, or spread over several hosts with the system database and the shared folders below
on the network (each host runs the same compose file without `storage-db`, pointing `REPORTING_STORAGE_URL` at one
PostgreSQL). Give PostgreSQL enough connections (about 10 per instance; `STORAGE_DB_MAX_CONNECTIONS`, default 300).

Moving an existing `data/` folder into PostgreSQL (one time; the folder is not changed):

```bash
REPORTING_DATA_DIR=./data python -m backend.app.storage.migrate --url postgresql://reporting:PASSWORD@host:5432/reporting
```

| Variable | Default | Meaning |
|---|---|---|
| `REPORTING_STORAGE` | `files` | `files`, `sql`, `mongodb` or `postgresql` (see "Where the service keeps its own data") |
| `REPORTING_STORAGE_URL` | — | The storage database (not a report data adapter) |
| `REPORTING_ORG_ID` | `default` | Written on every run and audit record (one value per client installation) |
| `REPORTING_SESSION_SECRET` | random per process | **Set it, the same in every instance**, or sign-ins only work on one |
| `REPORTING_ROLE` | `all` | `all`, `web` or `worker` (above) |
| `REPORTING_SCHEDULER` | `on` | May this instance hold the scheduler (one instance at a time does, by a lease); `off` = never |
| `REPORTING_SCHEDULER_POLL` / `REPORTING_JOB_WORKERS` | `20` s / `2` | How often schedules are checked / background reports made at the same time per instance |
| `REPORTING_QUEUE_POLL` | `2` s | How often a worker looks at the shared queue (at once when it queued the run itself) |
| `REPORTING_HEARTBEAT_SECONDS` | `10` | How often an instance writes its heartbeat; silent for three = stopped |
| `REPORTING_TIMEZONE` | `UTC` | Default time zone for new schedules and relative dates (e.g. `Asia/Karachi`) |
| `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD`, `SMTP_FROM`, `SMTP_SECURITY` | — / 587 / — / — / — / `starttls` | E-mail for scheduled reports, forgot-password codes and password notices |
| `REPORTING_RESET_CODE_MINUTES`, `REPORTING_RESET_APPROVAL_HOURS` | 10 / 24 | How long an e-mailed forgot-password code and an approved link work (also Admin → Limits) |
| `REPORTING_MAX_BODY_MB` | `25` | Larger request bodies get 413 |
| `REPORTING_HSTS` | `false` | Send Strict-Transport-Security on HTTPS (directly or via a trusted proxy) |
| `REPORTING_TRUSTED_PROXIES` | — | Proxies whose `X-Forwarded-For` / `X-Forwarded-Proto` are believed |
| `REPORTING_CLIENT_IP_HEADER` | — | Behind Cloudflare: `cf-connecting-ip`, the visitor's IP (only from a trusted proxy) |
| `REPORTING_SECURE_COOKIES` | `false` | Session cookie only over HTTPS. Set automatically on HTTPS, and behind a proxy listed in `REPORTING_TRUSTED_PROXIES` that sends `X-Forwarded-Proto: https`; `true` forces it |

### Folders every instance must share

The storage database holds the definitions; three kinds of **files** live on disk. With several instances each of these
folders must be **one folder they all see** (a Docker volume on one host, as in `deploy/docker-compose.yml`, or a
network share / NFS / cloud file share when the instances run on different hosts):

| Setting | Default | What is in it | What goes wrong when each server has its own |
|---|---|---|---|
| `REPORTING_ANALYTICS_DIR` | `<data>/analytics` | The imported records of every Analytics dataset (Parquet) | A dataset refreshed on server A is listed everywhere (the database), but dashboards on server B say *"The data file of the dataset … is not on this server"* |
| `REPORTING_EXPORT_DIR` | `<data>/exports` | Files of background runs (large exports, deliver later) | *Download* answers 404 when the load balancer sends it to another server than the one that made the file; Admin → Capacity shows *not shared* |
| `REPORTING_BACKUP_DIR` | `<data>/backups` | The backup taken before each schema upgrade (`db/recovery.py`) | The backup exists only on the instance that ran the upgrade; restore it from there |

The rest of `<data>` (logs, temporary files) may stay per instance. A refresh writes a new file and switches the
dataset to it only when the file is complete, so a dashboard on another instance never reads half a file; the shared
folder needs ordinary file locking and renames (NFS v4, SMB, cloud file shares do; object storage such as a bucket
mounted as a folder does not).

What every instance shares through the storage: reports, drafts, folders, data adapters and their secrets, users,
history, versions, schedules, run outputs, the audit log, sign-outs and the sign-in limit. Each instance notices a
publish or delete made by another within about three seconds. Service logs stay per container.

**Security headers.** Every page gets a Content-Security-Policy (only this site's scripts; inline styles; data/blob
images; blob frames for the PDF preview), `X-Frame-Options: SAMEORIGIN`, `X-Content-Type-Options: nosniff`,
`Referrer-Policy: same-origin` and a Permissions-Policy. Put the service behind HTTPS and set `REPORTING_HSTS=true`.

**Data adapters for SQL databases.** Give each adapter a database user that can only `SELECT`. PostgreSQL, MySQL and
Oracle queries run in a read-only transaction; SQL Server has no such mode, so every query is rolled back after it
is read — a SELECT-only login is the real protection there.

### On Kubernetes (`deploy/kubernetes/`)

The same stack as manifests: PostgreSQL, a worker, web pods with an autoscaler, the cut-off python-runner (a
network policy with no way in or out), an Ingress for HTTPS and ReadWriteMany claims for the shared folders. Every
pod runs under Pod Security *restricted*. `kubectl apply -k deploy/kubernetes`; the whole guide (image, storage,
secrets, scaling, upgrades, a managed database) is [docs/KUBERNETES.md](docs/KUBERNETES.md).

### Behind Cloudflare (`deploy/docker-compose.cloudflare.yml`)

A Cloudflare Tunnel (`cloudflared`, Cloudflare's open-source connector) carries visitors from Cloudflare to nginx.
The server then opens no port to the internet, and Cloudflare's WAF, DDoS protection and rate rules sit in front of
the service. The file's comments list the three steps (make a tunnel, add the public hostname, start the stack
with both compose files). It closes nginx's ports and sets `REPORTING_CLIENT_IP_HEADER=cf-connecting-ip`.
Sign-in locks, API rate limits, the admin IP allowlist and the audit log then see the visitor's own address.

- Without the tunnel (Cloudflare proxying to an open port), allow only Cloudflare's address ranges on ports 80/443
  in the firewall. Otherwise a visitor can go around Cloudflare and send any `CF-Connecting-IP` they like.
- Cloudflare's own rules are an extra layer. The service still checks every sign-in, right and rate limit itself.
- Check from outside that the origin answers only through the tunnel (`tools/flan_scan.py`, see
  `docs/SECURITY_TESTING.md`).

## Keeping the data safe (security checklist)

Checked in the security review (tests: `tests/test_security.py`, `tests/test_storage.py`):

| Area | What the service does | What you do |
|---|---|---|
| Sign-in and roles | Every data API needs a token or a `/server` session (a test calls every route without credentials); constant-time token checks; PBKDF2-SHA256 with 600 000 iterations (older hashes are upgraded at the next sign-in; a name that does not exist costs the same check, so the answer time does not reveal real usernames); an account is locked after 5 wrong passwords for 15 minutes (Admin → Limits → Sign-in, or `REPORTING_LOGIN_MAX_FAILURES` / `REPORTING_LOGIN_LOCK_MINUTES`; the sign-in page shows the last 3 tries; a new password unlocks it) and an address after twice that many, on all instances | Create named users in Admin → Users; give designer/admin roles only to people who build reports |
| Secrets at rest | Adapter URLs/passwords and the admin token are in `private_secrets.json` (mode 0600). With **`REPORTING_SECRETS_KEY`** they are encrypted (Fernet: AES + HMAC); an existing plain file is encrypted at the next start | **Set `REPORTING_SECRETS_KEY`** (a Fernet key or a passphrase of 32+ characters) and keep it outside the data folder / database backups. Losing it means re-entering the adapter passwords |
| Report databases | MongoDB pipelines: no writes (`$out`, `$merge`), no JavaScript, no server internals (`$currentOp`, `$indexStats`, …), no `system.*` collections or other databases. SQL: one read-only statement, bound values, read-only transaction (SQL Server: rolled back) | Give every adapter a **read-only database user** that can see only the reporting collections / tables |
| Uploads | `.mrd` / `.jrxml` are parsed with defusedxml (no DTD, entities or external references); 12 MB file and 25 MB request limits | — |
| Browser | CSP, `X-Frame-Options`, `nosniff`, HttpOnly + SameSite=Strict session cookie, JSON-only writes (no cross-site forms), HSTS when enabled | HTTPS in front (`deploy/nginx.conf`), `REPORTING_SECURE_COOKIES=true`, `REPORTING_HSTS=true` |
| Report files | Background/scheduled outputs are visible only to their owner (and admins) and are deleted after **`REPORTING_OUTPUT_DAYS`** (default 30) | Lower it if the reports hold sensitive data |
| API docs | `/docs` and `/openapi.json` are off in the Docker image | Keep them off in production |
| Tested | `tools/sanity_test.py security`: every route anonymously and without rights, raising one's own rights, API keys outside their folders / changed / in the URL, NoSQL and SQL injection, `$out` / `$merge` / `$function` / `system.users` / `$currentOp`, path traversal, a 60 MB body, cookie flags, security headers, a session after sign-out, sign-in timing (an unknown name takes as long as a real one), and every page, JavaScript file and answer scanned for passwords, keys and database URLs. Last run: 0 FAIL | Run it on a test server after every upgrade |
| Exports | Excel/CSV cells that start with `=`, `+`, `-`, `@` are neutralised (no formula injection) | — |
| Backups | — | Back up the storage database (or the data folder) and keep `REPORTING_SECRETS_KEY`, `REPORTING_SESSION_SECRET` and the admin token in a password manager, separately |

### Folder permissions (which team sees which reports)

`/server` → right-click a folder (or the **🔒 Permissions** button) → rules for users or roles (administrators only):

| Level | Gives |
|---|---|
| **None** | The folder and its reports are hidden (they answer 404, as if they did not exist) |
| **Run** | See, run, run in the background, schedule (designers) |
| **Manage** | Also edit, copy/move into, upload into, download the `.mrd`, versions — designer and admin roles only |

A rule applies to the folder and all its subfolders; the nearest folder with a rule wins, and in one folder a user
rule wins over a role rule. Without rules the role decides (viewer = Run, designer = Manage). A viewer never gets
more than Run; administrators always have everything. Example for two teams: on the root give `viewer` **None**, on
`/Finance` give the finance users **Run**, on `/HR` the HR users. Subreports and scheduled jobs are checked too (a
job stops working when its owner loses the permission). The dialog shows, per user, what they get and why.

Known limits: the permissions are for `/server` sign-ins. Token access (`/generate` with the admin token or a
signed link, the designer token) is not limited by folders — keep those tokens for trusted systems. Designers can
query any registered data adapter, so adapter users must be limited in the database itself.

## Analytics (datasets and dashboards)

`/analytics` turns data from any data adapter into dashboards. It is on when `REPORTING_ENABLED_AREAS` contains
`analytics` (the default).

1. **Dataset**: a data adapter plus a query (aggregation JSON, mongosh, JavaScript or SQL). Its records are imported
   into a compressed Parquet file (DuckDB) under `data/analytics/` (`REPORTING_ANALYTICS_DIR`). Nested fields become
   columns such as `customer.city`. Dashboards read this file, never the source database, so a busy dashboard puts no
   load on MongoDB or SQL Server. A dataset is imported again by hand, on a schedule (every N minutes, at least
   `ANALYTICS_MIN_REFRESH_MINUTES`), or by `POST /api/v1/analytics/datasets/{id}/refresh`. A failed import keeps the
   previous file, so dashboards keep working, and the error shows on the dataset.
2. **Model**: relationships between datasets on a shared column (for example orders `Branch` = branches `Code`), even
   when the datasets come from different databases. A visual can then group or filter one dataset by columns of the other.
3. **Dashboards**: cards (KPI), column, bar, line, area, pie, donut, scatter, map, machine learning, table and slicer visuals on a 12-column
   grid (map: country names or codes, well-known cities, or latitude and longitude columns). **Auto refresh** in a dashboard's toolbar asks again every 10 seconds to every hour. Clicking a bar or a slice filters the other visuals; slicers and dashboard filters do the same.

4. **ML lab**: regression (linear, ridge, polynomial, logistic), decision tree, random forest, nearest neighbours,
   forecast, K-means groups, unusual records, correlation and PCA on a dataset; compares models on records kept aside,
   answers "what if", and adds the result to a dashboard. Large datasets are sampled; models are trained again on every
   query and are not stored.
5. **From a query**: Query page → **Use in Analytics** opens a new dataset with that query filled in.

| Right | May |
|---|---|
| Report Server | see and open the dashboards in the folders they may see (read-only, filters work), like reports |
| Report Server + Designer/Admin with Manage on the folder | also download a dashboard (`.mdash`), upload one, move it; delete needs Admin |
| Analytics | open dashboards, filter them, make dashboards and change their own |
| Analytics + Designer or Admin | also make and import datasets and change the model |
| Admin / super admin | also change or delete anybody's dashboard |

**Admin → Analytics** (the Admin right is enough; the Analytics right is not needed) is where administrators
control it: every dataset with its source, status, records, size, last import, schedule and the dashboards using it,
with **Import now**, a schedule picker (or *Only by hand* to pause) and **Delete**; every dashboard with its owner and
**Change owner** (when someone leaves; users that no longer exist are marked); the recent imports with their errors;
disk space used and free; the limits in force; and **Remove leftover files** for Parquet files no dataset uses any more.
Each action is in the audit trail. Who may *see* a dashboard is set with the folder permissions on the Report Server;
who may *make* datasets with the rights in Users & rights.

**Dashboards on the Report Server.** A dashboard lives in a repository folder (default **Analytics**) and is listed on
`/server` next to the reports. The folder permissions apply to it exactly as to reports (also in `/analytics`), and
deleting a folder deletes its dashboards (their datasets stay). **Download (.mdash)** gives one JSON file with the
dashboard, its datasets' definitions (adapter ID, query, column model) and their relationships; no data and no
adapter addresses or passwords. **Add Resource** (or **Import** in Analytics) uploads it into any folder: datasets that
are already on the server with the same query are reused, others are created and imported; another data adapter can
be chosen when the file's adapter is not on this server.

**Dashboard files from a desktop BI tool (.pbit, .pbix).** Analytics → Dashboards → **Import** also takes a template
(`.pbit`) or a report file (`.pbix`). A `.pbix` keeps its data model and data in a closed binary format, so the browser takes only its report
part (pages and visuals) out of the file and sends that — no data is uploaded and the file size does not matter. Its
tables and columns are then known only from the visuals' fields: formula measures, column types and relationships are
missing, so visuals on measures are left out and two tables must be related in **Model**. For the full model, export the
report as a template (`.pbit`) in the desktop tool that made it, and import that. A dialog lists the pages (each becomes a dashboard) with what changes on each, and every table the
chosen pages use: match it to a dataset here (suggested when the names are the same), a new dataset on one of this
server's data adapters (the collection or SQL table is suggested from the template's query source), or leave it
out. Converted: cards, column/bar/line/area/pie/donut/scatter charts, tables, matrices (as tables) and slicers at about
the same place; summaries of columns, date levels (year, quarter, month, day), simple measures (`SUM`, `AVERAGE`,
`MIN`, `MAX`, `COUNT`, `COUNTA`, `DISTINCTCOUNT`, `MEDIAN` of one column, `COUNTROWS` of a table) and the
relationships. Not converted: other formula measures, query (data shaping) steps, page and report filters, formatting, text boxes and images.
Columns are matched by name (ignoring case); a field the chosen dataset does not have is left out and named in the
result. API: `POST /api/analytics/powerbi/inspect` and `POST /api/analytics/powerbi/import` (the file as base64, at
most 15 MB; modellers only).

Every change to a dataset, relationship or dashboard is in the audit trail (`analytics.…`); every import is in the
run log (channel `analytics`) and in the dataset's import history. API keys see the datasets and dashboards in their
folders (folder **Analytics** when none is set).

| Setting | Default | What it limits |
|---|---|---|
| `ANALYTICS_IMPORT_MAX_ROWS` / `ANALYTICS_IMPORT_MAX_TIME_MS` | 5 000 000 / 30 min | records and time of one import |
| `ANALYTICS_QUERY_MAX_ROWS` / `ANALYTICS_QUERY_TIMEOUT_SECONDS` | 5 000 / 30 s | rows and time of one visual |
| `ANALYTICS_MEMORY_LIMIT` / `ANALYTICS_THREADS` | 1GB / 2 | memory and CPU of one query (DuckDB spills to disk above it) |
| `ANALYTICS_REFRESH_WORKERS` | 1 | imports running at once in this process |
| `ANALYTICS_PYTHON_TIMEOUT_SECONDS` / `ANALYTICS_PYTHON_MEMORY_MB` | 120 s / 2048 | time and memory of one Python script (its own process) |
| `ANALYTICS_PYTHON_MAX_ROWS` | 1 000 000 | rows a Python script reads from one dataset and may return |
| `ANALYTICS_PYTHON_CPU_SECONDS` | the time limit | CPU time one script may use (0 = none; the time limit still applies) |
| `ANALYTICS_PYTHON_MAX_OUTPUT_MB` | 512 | the largest result one script may write |
| `ANALYTICS_PYTHON_AT_ONCE` | 2 | scripts running at the same time (per instance, and per Python runner) |
| `REPORTING_PYTHON_REQUIRE_ISOLATION` | off (on in compose) | a script runs only away from the service; otherwise it does not run |

**Python scripts** (the *Python scripts* right, with Analytics): a script reads up to five datasets with pandas,
scikit-learn and scipy and can be saved as a dataset that runs again on every refresh. Each run is a separate Python
process with an empty environment, a temporary folder, the time, CPU, memory and output limits above, and guard rails (no network,
no files of the server, no other programs, no ctypes, no reaching the guard itself). On Windows the process is in a
job object that allows no second process and no clipboard or desktop; on Linux it gets no core files, 256 open files
and 2 GB per file. Those guard rails stop mistakes and curious scripts; they are not a container. For a hard boundary
choose `REPORTING_PYTHON_RUNNER`:

| Value | Each script runs in | Needs |
|---|---|---|
| `process` (default) | a guarded child process (above) | nothing |
| `service` | the **python-runner** service: its own container with no network, a read-only file system, no secrets, user nobody, no capabilities, memory/CPU/process caps; it shares only a job folder with the service (`REPORTING_PYTHON_SPOOL`). The default in Docker compose | the `python-runner` container (compose starts it) |
| `docker` | its own container: no network, read-only, memory/CPU/process caps, no privileges, user 65534 | Docker or Podman, `REPORTING_PYTHON_IMAGE` |
| `bwrap` | a bubblewrap sandbox (Linux): new namespaces (no network), only Python's folders and its work folder visible | `bwrap` installed |
| `off` | nothing: Python scripts and Python pipeline steps are switched off | — |

Give the right only to people you trust with the data, or use `service`, `docker` or `bwrap`.

**Fail-closed.** With `REPORTING_PYTHON_REQUIRE_ISOLATION=true` (on in compose) a script does not run when:
- the runner is `process`;
- no Python runner has written its heartbeat in the job folder for 15 s (the message says so);
- or a limit cannot be set in the script's process.

Nothing falls back to running inside the web or worker instance. How the service and the runner trade jobs (only
through files: no port is open between them) is explained at the top of `backend/app/analytics/pyrunner.py`. In
compose, the runner gets `PYTHON_RUNNER_MEMORY` (default 4g) and `PYTHON_RUNNER_CPUS` (default 2) in total, and
`ANALYTICS_PYTHON_AT_ONCE` scripts at the same time. More runners: `--scale python-runner=N`; a rename lets only one
runner take each job.
Every run is in the audit trail (`analytics.python.run`).

**Pipelines (ETL / ELT)** (the *Pipelines (ETL)* right, with Analytics): steps over datasets — source, filter, choose
columns, remove duplicates, fill empty, change type, new column, join, stack, group & total, sort, SQL and Python —
whose last step is loaded as a dataset that runs again on refresh or on its schedule. Blocks and SQL steps run in one
DuckDB connection that can read only the source datasets' files and its own temporary folder; Python steps need the
Python scripts right too and run like Python scripts. `ANALYTICS_PIPELINE_TIMEOUT_SECONDS` (default 900) stops a run;
every step may have at most `ANALYTICS_IMPORT_MAX_ROWS` rows. Runs are in the audit trail (`analytics.pipeline.run`).

Size the server for it: the Parquet file is usually 5–20× smaller than the source data (20 000 orders ≈ 250 KB), and
a query reads only the columns it uses. Several servers behind a load balancer **must** have `REPORTING_ANALYTICS_DIR` on
one shared folder (see "Folders every instance must share"); imports run on whichever server received the request or
the schedule.

## Large reports and many users

A report server must not fall over when many people press *Run* at once, or when one report asks for years of data.
The service protects itself in four layers:

| Layer | What happens | Setting (`.env`) |
|---|---|---|
| **1. Report places** | Every report run (query + PDF/Excel/CSV) needs a *place*. There are a fixed number per process; a request that finds none waits up to 15 s in line, then gets `503 Busy, try again` with `Retry-After`. Memory use therefore has a ceiling: places × rows per run, however many requests arrive. | `REPORT_MAX_CONCURRENT` (default: CPU count, 2–8), `REPORT_QUEUE_WAIT_SECONDS` |
| **2. Fair share** | One user may hold only 2 places at once; all API keys, tokens and links together at most half of them, so one website (or a script in a loop) cannot lock out everybody else. Over it → `429`. | `REPORT_MAX_PER_CALLER` |
| **3. Direct runs are capped** | A run in the browser or by URL reads at most `REPORT_MAX_ROWS` records and stops after `REPORT_MAX_TIME_MS` (the database cancels the query). Above the cap the answer is `413` with: *run it in the background as CSV or Excel*. PDF is always capped: a 100 000-page PDF helps nobody. Plus the per-key rate limit. | `REPORT_MAX_ROWS` (10 000), `REPORT_MAX_TIME_MS` (30 s), `REPORTING_API_RATE_PER_MINUTE` |
| **4. Big exports stream to disk** | A **background** CSV/Excel run (Run in background, schedules, `POST /api/v1/reports/{id}/jobs`) reads the database in batches of 2 000 with a cursor (MongoDB batch cursor, PostgreSQL server-side cursor, MySQL unbuffered cursor, Oracle array fetch) and writes each batch straight into the file. Memory stays a few MB whether the result is 10 000 or 1 000 000 rows / several GB. The file is downloaded from disk (`GET /api/v1/jobs/{id}/file`), and files over 15 MB are not e-mailed (the e-mail gets the link). | `REPORT_EXPORT_MAX_ROWS` (1 000 000), `REPORT_EXPORT_MAX_TIME_MS` (10 min), `REPORTING_JOB_WORKERS` (2), `REPORTING_EXPORT_DIR` |

Watch it in **Admin → Overview → Capacity** (this instance: places in use, waiting, turned away, the limits) and
**Admin → Capacity** (every instance, the shared queue, and how many instances a number of people needs).

**What one instance carries (measured with `tools/sanity_test.py load`, TESTING.md → 12).** On one PC (the client,
MongoDB and the service together), with a mix of sign-ins, Designer previews, Report Server runs (CSV, Excel, PDF,
a 9 000-row CSV), dashboards, Query and API-key calls by URL, each person clicking every ~3 s:

| People at once | Answers / s | Typical wait (p50) | Errors |
|---|---|---|---|
| 10 | 3 | 0.02–0.2 s | 0 |
| 50 | 9 | 0.03–1.9 s | 0 |
| 100 | 10–11 | 1–6 s | 0 |
| 250 (1 instance → 3 instances) | 9.6 → 13.6 | 1.2–7.7 s → 0.8–2.5 s | 0 wrong answers |
| 1000 | 20 | 35–50 s | 5 % of sign-ins timed out on the client |

Nothing crashed and memory stayed under 600 MB, but one process does about **10 report-sized requests a second**.
Each one costs 30–170 ms of Python work (PDF / Excel / CSV), and Python runs one thread at a time, so more threads
do not help. Plan about **1 instance per 50–100 active people**, and add instances behind the load balancer
(`deploy/docker-compose.yml`, `--scale web=N`) rather than threads; Admin → Capacity makes the plan. Any instance
answers any request: "deliver later" tickets, the background queue, sessions and the API-key rate limits
(`REPORTING_RATE_STORE`) are shared through the system database, so another load balancer (cloud, IIS ARR,
Kubernetes) needs no sticky sessions either. A sign-in costs
~0.25 s of CPU on purpose (PBKDF2, 600 000 rounds), so 1000 people signing in within one minute need a few cores.
`REPORTING_WORKER_THREADS` (default 200) sets how many requests may wait inside the service at once.

**Sizing** (rule of thumb): one place needs about *rows × columns × 200 bytes* of RAM while it renders (10 000 × 20
columns ≈ 40 MB, a PDF a little more). With 8 places, keep ~1 GB per worker process free for reports. If people get
`503` often, add CPU/RAM and raise `REPORT_MAX_CONCURRENT`, or run more instances behind the load balancer (see
"Several instances" above; then point `REPORTING_EXPORT_DIR` at a shared disk). Excel has a hard limit of 1 048 576 rows
per sheet; ask for CSV beyond that.

**Years of data.** Two settings keep a long range from turning into one huge query:

* **Large exports in slices** (Report Server → a report → Overview → *Large exports*): for a report with a *from* and a
  *to* date parameter, a background or scheduled CSV / Excel export bigger than a normal run reads its range a month
  (or a day, week, year) at a time, one query after another, into the same file. Say whether the query uses the end
  date with `<=` (inclusive) or `<` (exclusive), so no day is read twice or missed. Each query then needs only the index
  on the date and little memory, however many years are asked for.
* **Incremental dataset refresh** (Analytics → a dataset → *Years of data*): the query filters on a parameter, e.g.
  `WHERE updated_at >= $P{since}` (MongoDB: `{ "$match": { "updatedAt": { "$gte": $P{since} } } }`). The first refresh
  reads from the start value; each later one only from the largest value already imported. With a **key column**,
  records read again replace the old ones (use `>=`, so nothing on the edge is lost); without it they are added.
  *Full refresh* reads everything again.

**On the database side** (this matters as much as the app): give reports **indexes** on the fields they filter by
(dates, branch, identifier), a **read-only** user, and, for MongoDB, run reports against a **secondary** /
analytics node (`readPreference=secondaryPreferred` in the adapter URL) so a heavy report never slows the
application that writes the data. Ask report designers to filter by a date range parameter instead of reading
"everything".

## Forgotten passwords

**Other people** choose under *Forgot your password?* on the sign-in page:

* **A code by e-mail** (when `SMTP_HOST` / `SMTP_FROM` are set): a 6-digit code goes to the account's e-mail address and
  is typed on the sign-in page together with the new password. It works once, for 10 minutes (Admin → Limits →
  Sign-in → *Forgot password: e-mailed code*, or `REPORTING_RESET_CODE_MINUTES`, 3-60). Five wrong codes end it.
* **Ask an administrator**: the request waits in Admin → Users → Password requests. Approving it gives a one-time link
  to pass on; it works for 24 hours (*Forgot password: approved link*, `REPORTING_RESET_APPROVAL_HOURS`, 1-168).

The answer never says whether an account exists. Every request is e-mailed to the administrators who have an e-mail
address (and to `REPORTING_ALERT_EMAIL`); every changed password is e-mailed to its owner. None of the last 5
passwords of an account can be chosen again (old hashes are kept in `password_history`, never the passwords).
Links e-mailed by earlier versions keep working until they expire; new ones are not sent.

## If a super admin forgets the password

A super admin gets no e-mailed code and no approval from somebody else: those would let whoever reads their mailbox,
or another administrator, take over the highest account. There are two ways back.

**1. A recovery code.** In *My account → Recovery codes* a super admin makes 10 one-time codes (the current password
first) and keeps them somewhere safe, away from the computer. On the sign-in page: *Forgot your password? → I am a
super admin: use a recovery code*, then the username, one code and the new password. Each code works once; making new
codes stops the old ones. Only a hash of each code is stored. Five wrong codes for an account (or from one address)
wait 10-60 minutes. The account menu warns a super admin who has 3 codes or fewer left.

**2. The server command.** No database editing is needed. Anybody who can open a shell on the server (and so could
read `.env` anyway) runs:

```bash
python -m backend.app.reset_password                       # list the accounts, super admins first
python -m backend.app.reset_password admin                 # type a new password twice (hidden, 12+ characters)
python -m backend.app.reset_password admin --generate      # or: print a strong random password once
python -m backend.app.reset_password admin --make-super-admin   # also make the account a super admin again
docker compose exec reporting python -m backend.app.reset_password admin   # in Docker
```

It works with every system database (files, SQL Server, PostgreSQL, MySQL, Oracle, SQLite, MongoDB), enables the
account again, signs out all its sessions and writes the audit event `user.password_recovered`. Tip: keep **two**
super admins, both with recovery codes.

## What to keep (deployment record)

**Admin → Deployment record** (super admins only) makes this record for you, from the running service:

- the service: version, build (git commit, or `REPORTING_BUILD_COMMIT` in an image), server, platform, system database;
- every setting it runs with. A **secret** (token, secret, password, key, the storage URL) is never shown: only *set /
  not set* and a 12-character **fingerprint**. Compare it with the copy in the password manager:
  `python -m backend.app.deploy_record --fingerprint` asks for a value (not shown) and prints its fingerprint;
- data sources (where, database, user — never passwords), API keys (name, owner, scopes, folders, addresses, dates —
  never the key), super admins and their recovery codes left, the limits you chose, the latest backups;
- **notes** the service cannot know (servers, TLS renewal, proxy, where the secrets and backups are kept, the last
  restore test, people to call). Write *where* things are kept, never a password;
- **the history of starts**: each start keeps the version, build and settings (secrets as fingerprints) and what
  changed since that server's previous start (table `deploy_starts`, last 200 rows). A changed secret is written to the
  audit log (`deploy.secret_changed`) and raises the Monitoring alert `secret_changed` for 24 hours;
- **Needs attention**: a missing session secret or secrets key, fewer than two super admins, a super admin without
  recovery codes, no backup in the last 7 days, empty notes.

Download it as **Markdown** or **PDF** (`/api/admin/deploy-record/download?format=md|pdf`; viewing, notes and
downloads are in the audit log) and keep one per environment (staging, production) in your password manager or a
restricted wiki. **Never** in Git, e-mail or chat. `python -m backend.app.deploy_record --markdown record.md` writes it
on the server. The table below says what each part is for:

| Keep | Why | If lost |
|---|---|---|
| `REPORTING_ADMIN_TOKEN` | Automation | Set a new one in `.env` and restart (sessions are signed out unless `REPORTING_SESSION_SECRET` is set) |
| `REPORTING_SESSION_SECRET` | Signs sign-ins and API-key links | Set a new one: everybody signs in again, links given out stop working |
| `REPORTING_SECRETS_KEY` | Decrypts data-source passwords | Re-enter every data adapter's password in Admin → Data sources |
| `REPORTING_ACCESS_SECRET`, `REPORTING_DESIGNER_TOKEN` | Older token access | Make new ones, give them to the systems that use them |
| `REPORTING_STORAGE` / `REPORTING_STORAGE_URL` | Where the service keeps its own data (system database) | You cannot find reports, users and keys |
| Data adapter connection details (host, database, read-only user) | To re-create adapters | Ask the DBA |
| API keys: **name, owner, which website/IP, folders, scopes, created** (not the key itself, which is only on the website server) | To know whom to call when rotating | Rotate the key (old secret works during the grace period) |
| Super admin user names (2+), and where each keeps their recovery codes | Recovery | A recovery code, else `reset_password` (above) |
| Server: host names, ports, TLS certificate renewal date, reverse proxy config, service/Docker command | Restart and renewal | — |
| Limits you chose: `REPORT_MAX_*`, `REPORT_EXPORT_*`, `REPORTING_JOB_WORKERS`, `REPORTING_OUTPUT_DAYS`, `ANALYTICS_*`, `REPORTING_LOGIN_*` | Capacity decisions | Defaults apply |
| Backups: what is backed up (storage database or data folder, **excluding** `data/exports`; `data/analytics` is optional: datasets can be imported again from their sources), how often, where, and the last restore test | Disaster recovery | — |

Back up the secrets **separately** from the database backup: a stolen backup without `REPORTING_SECRETS_KEY` does
not reveal the data-source passwords.
