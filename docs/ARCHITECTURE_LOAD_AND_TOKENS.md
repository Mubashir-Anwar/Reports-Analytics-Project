# Architecture: sign-in tokens, data storage and server load

This document answers three questions about Analysis, from the point of view of the system as a whole:

1. How does sign-in work: access token, refresh token, API keys, signed links, and how are "Request an account"
   and "Forgot password" kept safe from bots?
2. Where and how is data kept?
3. When a data model is loaded in Analytics, or many reports and queries run, what does that do to the server
   (Docker / Kubernetes), and how is the server kept from crashing?

The last part ends with a measured crash test (`tools/stress_test.py`).

---

## 1. The system at a glance

```
 Browser (React pages)            Client systems (API keys)            Scheduler / flows
        │  cookies: rs_session + rs_refresh   │  X-API-Key / signed link            │
        ▼                                     ▼                                     ▼
 ┌──────────────────────────────── web instance(s), FastAPI ─────────────────────────────────┐
 │ middleware: token refresh → area policy → body size → LOAD SHEDDING → handler → audit     │
 │ handlers run in worker threads (offload.ThreadedRoute)                                     │
 │ gates:  RunGate (reports) · analytics gate (DuckDB) · Python runner · rate limits          │
 └───────┬───────────────────────────────┬───────────────────────────────┬───────────────────┘
         │ read-only queries             │ Parquet files                 │ rows / documents
         ▼                               ▼                               ▼
 Client data sources              Analytics folder (shared)        System database
 MongoDB, SQL Server, Oracle,     one .parquet per dataset         files · PostgreSQL · SQL Server ·
 MySQL, PostgreSQL, files …       (zstd, columnar)                 MySQL · Oracle · SQLite · MongoDB
```

* **Web instances** answer people and API calls. They hold no state of their own: sessions, tickets, rate counts and
  files are in the system database or the shared folder, so any number of instances can run behind a load balancer
  without sticky sessions.
* **Worker instances** (`REPORTING_ROLE=worker`) run scheduled reports, background exports and dataset imports.
* **The Python runner** runs Analytics Python scripts in a separate, locked-down container.

---

## 2. Sign-in: access token and refresh token

### Before

One signed cookie (`rs_session`) lived for the whole session (8 hours). It could be ended early (sign-out list, one
browser per user, `sessionVersion`), but a copied cookie stayed usable until one of those happened.

### Now

| | Access token | Refresh token |
|---|---|---|
| Cookie | `rs_session` | `rs_refresh` |
| What it is | signed JSON: user, session id, `sessionVersion`, expiry (HMAC-SHA256) | 32 random bytes; the server keeps only its SHA-256 |
| Lives | `REPORTING_ACCESS_MINUTES` (default **15 minutes**) | `REPORTING_SESSION_HOURS` (default **8 hours**) |
| Checked | on every request, without a database read | only when the access token is over |
| Used | many times | **once** (rotation) |
| Flags | httpOnly, SameSite=Strict, Secure on HTTPS | the same |

**Flow**

```
 sign-in ──► rs_session (15 min) + rs_refresh (8 h, stored as SHA-256, family = session id)
 request with a good rs_session ──► served (no database read)
 rs_session over ──► next request brings rs_refresh:
                     server checks it (exists, not used, user active, same sessionVersion, session not ended)
                     ──► new rs_session + NEW rs_refresh, old one marked used ──► request served
 old rs_refresh comes back after 30 s ──► it was copied: the whole session ends on every instance,
                                           audit event auth.refresh_reused
 sign-out / new password / Sign out everywhere / account off ──► every refresh token of that session ends
```

Why this design:

* **Short access tokens** limit what a stolen access cookie is worth to minutes.
* **Rotation with reuse detection**: a stolen refresh token is detected the first time both the thief and the real
  browser use it, and both are signed out.
* **Done in the middleware**, so pages and API calls need no change and a user never sees the sign-in page while the
  session lasts. Two requests sent at the same moment with the same old cookie both work (30-second grace), so a page
  that loads 12 visuals at once never signs its user out.
* **Shared state**: refresh tokens live in the system database (table `refresh_tokens`), so a sign-out on one
  instance ends the session on all of them. Refresh tokens, ended sessions, counted tries and used forms are one row
  each (`refresh_tokens`, `security_state`): two instances writing at the same moment never lose each other's change,
  and "used once" is decided by the primary key of the database.

### Other ways in (unchanged)

| Caller | Credential | Notes |
|---|---|---|
| Client systems | API key `mrk_<id>_<secret>` | SHA-256 stored, scopes, owner's rights, per-minute and per-day limits, rotation with overlap |
| A browser opened by a client system | signed link (HMAC, `Expires`) | made from an API key, short-lived |
| Embedded dashboards | embed token | signed, short-lived, one dashboard |
| Server tools | admin token | only from allowed networks; never in a browser |

Passwords use PBKDF2-SHA256 with a per-user salt; an unknown name costs the same time as a wrong password, and
wrong passwords lock the name (Admin → Limits).

### The open doors: "Request an account" and "Forgot password"

Everything above needs a credential. Two forms on the sign-in page can be sent without one. The first is
"Request an account", so a script could send it thousands of times, fill the admin list with fake people, or send the
same person again and again. It is guarded in layers:

| Protection | What it does |
|---|---|
| One-time form token | When the page opens the form it gets a signed token (HMAC, 2 hours). No token, a made-up one, or one already used: refused. A field error does not use it up, so a person can fix the field and send again. |
| Not too fast | Sent less than 4 seconds after the form opened (`REPORTING_ACCOUNT_REQUEST_MIN_SECONDS`): refused. People need time for seven fields; a script posts at once. |
| Hidden field | A `website` field people never see. A bot that fills every field gets the normal answer, but nothing is stored or e-mailed; the audit log says `user.requestDropped`. |
| Per computer | 3 requests in 10 minutes and 10 a day. |
| Everyone together | 30 an hour (`REPORTING_ACCOUNT_REQUESTS_PER_HOUR`), for a bot that uses many addresses; 200 waiting at most. |
| Same details once | A request with the same e-mail (`sana+x@` and `s.a.n.a@` count as `sana@`) or the same username while one waits, or within a day of a rejection, is not stored again; the audit log says `user.requestRepeated`. |
| Admin e-mail | At most one every 10 minutes, with how many requests are waiting. |

Every answer that is not a field error reads the same, so a bot cannot tell whether its request was kept, dropped
or already there. The counters live in the shared state, so the limits hold across several instances.

"Forgot password" is the second form anyone may send. It gets the same kind of guard
(`backend/app/security/form_guard.py` holds the shared parts):

| Protection | What it does |
|---|---|
| One-time form token | `password-help` gives a signed token for the "Forgot password" form; no token, a made-up one or one used before: refused. The page fetches a new one after each send. |
| Not too fast | Sent less than 2 seconds after the form opened (`REPORTING_FORGOT_PASSWORD_MIN_SECONDS`): refused. |
| Hidden field | A bot that fills it gets the normal answer; no code, no request, no e-mail (audit: `auth.password_reset_dropped`). |
| Per computer | 5 in 10 minutes and 20 a day. |
| Everyone together | `REPORTING_PASSWORD_RESETS_PER_HOUR` (60) an hour, for a bot on many addresses. |
| Per account | One request every 2 minutes and 5 a day: nobody's inbox can be flooded with codes; a repeat gets the normal answer and changes nothing (audit: `auth.password_reset_repeated`), so an earlier code still works. |
| E-mail to admins | At most one per account every 10 minutes. |

Every counter is trimmed by its own window: a 10-minute counter (a wrong sign-in, say) never wipes a daily limit or
a used form token.

---

## 3. How data is kept

**Client data is not copied.** Reports, the Query workspace and dashboards read the client's own databases with
read-only queries (no `$out`, `$merge` or JavaScript in MongoDB; one read-only statement in a rolled-back transaction
in SQL), each with a time limit and a row limit. The one exception is a cell changed on purpose in Query with the
Edit data right (audited).

**Analytics keeps a columnar copy.** Importing a dataset runs its query once and writes the records to one Parquet
file (column by column, zstd-compressed) in the analytics folder:

* the records are streamed to disk while they are read (never all in memory), then turned into Parquet by DuckDB;
* dashboards read the Parquet file with DuckDB, never the client's database, so many people looking at a
  dashboard put no load on the client's database;
* a refresh writes a new file and switches to it when it is complete, so a dashboard never sees half a dataset.

**The service's own data is in the system database**, on the backend the client chooses (files, PostgreSQL, SQL
Server, MySQL, Oracle, SQLite or MongoDB), with the same tables everywhere:

| Kind | Tables / collections |
|---|---|
| People and rights | `users`, `user_rights`, API keys, recovery codes, user settings |
| Reports | `folders`, `workspace_reports`, `server_reports`, `report_versions`, `report_history` |
| Analytics | `rs_analytics_datasets`, `_relationships`, `_dashboards`, `_refreshes` |
| Work done | `runs`, `run_files`, `run_deliveries` |
| Audit | `audit_events`: append-only, each event stores the hash of the one before it |
| Secrets | `secrets`: one row per secret, encrypted (Fernet) with `REPORTING_SECRETS_KEY` |
| Shared state | signed-out sessions, refresh tokens, failed sign-ins, rate counts, the instances' heartbeats |

Ids and times are made by the service (not the database), times are UTC, and Admin → System database copies
everything to another backend without deleting the original.

---

## 4. Does loading a data model in Analytics put load on the server?

Yes — on the **web instance that runs the queries**, not on the client's database. In detail:

| Work | Where it runs | What it costs | What bounds it |
|---|---|---|---|
| Import / refresh a dataset | worker (or web with one instance) | client DB: one query; server: disk + one DuckDB conversion | `ANALYTICS_REFRESH_WORKERS` (1), row and time limits, streamed to disk |
| A dashboard opens (N visuals) | web | N DuckDB queries on Parquet; memory up to `ANALYTICS_MEMORY_LIMIT` each | analytics gate (`ANALYTICS_QUERIES_AT_ONCE`), time limit, row limit, result cache |
| A report (PDF / Excel / CSV) | web or worker | rows in memory + the file | RunGate: reports at once, per user, rows, time |
| Query workspace | web | documents in memory | 500 documents, time limit, **16 MB per answer** |
| Python in Analytics | Python runner container | its own CPU / memory | runner limits, fail closed |

**The memory is what can kill a container.** Kubernetes and Docker kill a container the moment it goes over its
memory limit (OOMKilled): every request on it fails and it restarts. CPU over its limit only makes things slower.

### Problems found while checking this

1. **The CPU count was the node's, not the pod's.** Inside a container `os.cpu_count()` returns every CPU of the
   machine. On a 32-CPU node the default allowed 32 ÷ 2 = **16 analytics queries at once of 1 GB each = 16 GB in
   an 8 GB pod**. A busy morning of dashboards could get the pod killed.
2. **Nothing looked at the process as a whole.** Each feature had its own limit, but reports, dashboards, queries
   and imports together could still pass the container's memory.
3. **A Query answer had no size limit.** 500 documents of up to 16 MB each could be 8 GB for one click.

### What was added (backend/app/overload.py)

1. **Container-aware sizing.** The CPU quota (`cpu.max`) and the memory limit (`memory.max`) are read from the
   container's cgroup (v2 and v1). Default reports at once and analytics queries at once now follow the pod.
2. **A memory budget.** `(analytics queries + imports) × ANALYTICS_MEMORY_LIMIT + reports × 64 MB` must fit in 70 %
   of the limit; analytics queries at once are lowered until it does. The plan is written to the log at start
   ("Memory plan: …"). An administrator's own `ANALYTICS_QUERIES_AT_ONCE` always wins.
3. **Load shedding.** Above **85 %** of the memory limit, or with more than 64 heavy requests inside, a NEW heavy
   request (query, analytics, report, export, import, AI) is answered at once with **503 and Retry-After: 5**.
   Running work finishes; pages, sign-in, the menu, health checks and sign-out keep answering. People see
   "The server is busy … try again in a few seconds" instead of a dead server.
4. **Readiness.** Above **95 %**, `/ready` answers 503, so the load balancer sends new people to the other
   instances until this one recovers. Liveness (`/health`) is not changed, so Kubernetes does not restart a busy pod.
5. **Query answers stop at 16 MB** (`REPORTING_QUERY_MAX_MB`) and say "size limit"; one big document still shows.
6. Each instance's heartbeat now includes memory use, heavy requests and how many were turned away (Admin →
   Capacity / Monitoring).

All of these are settings (docs/SETTINGS.md, "server load").

---

## 5. Crash test

`python tools/stress_test.py --users 40 --seconds 75 --memory-mb 1500` starts its own server and runs the same mixed
load twice: with the protections switched off ("old") and as shipped ("new"). Every virtual user clicks at random:
pages and the menu, Query (big documents and an aggregation), an Analytics dashboard (every visual in one batch) and a
CSV report. The access token lives one minute, so refresh-token rotation runs under load too.

Measured on 2026-12-09 on a Windows laptop (16 CPUs), local MongoDB, 40 people each signed in with their own account.

**Run A: a 1500 MB container (the normal case)**

| | Protections off | Protections on |
|---|---|---|
| Peak memory | 390 MB | 350 MB |
| Calls / errors / signed out | 1755 / 0 / 0 | 1908 / 0 / 0 |
| Pages p50 / p95 | 1106 / 1751 ms | 980 / 1882 ms |
| Query (big documents) p50 | 1141 ms | 968 ms |

With room to spare nothing is turned away; every call succeeds and the access token is refreshed under load (one
minute tokens, 40 sessions) without one 401.

**Run B: a 300 MB container (too small on purpose)**

| | Protections off | Protections on |
|---|---|---|
| Peak memory | **419 MB — over the limit: OOMKilled in a pod** | 346 MB |
| Calls answered | 1284 | 3023 |
| Succeeded | 1284 | 2187 |
| Answered "busy" (503 + Retry-After) | 0 | 836 |
| Errors (5xx) / signed out | 0 / 0 | 0 / 0 |
| Pages and menu | 391 ok, p50 1090 ms | **913 ok, p50 483 ms** |

Without protections the process simply grows: in Kubernetes or Docker it would have been killed and every one of the
40 people would have lost what they were doing. With them, new heavy work is turned away at once while every page
still answers (and answers twice as fast), and more work gets done in total.

What the test also showed, and what was fixed because of it:

* **401 at the refresh moment.** A request whose access token was good in the middleware had run out by the time
  its handler read it. The access token is now refreshed in the last quarter of its life (at most 2 minutes before).
* **Memory read as 0 on Windows**, so nothing was ever shed there. The handle is now passed as 64-bit
  (`tests/test_overload.py` checks the reading is real).
* **Small pods:** DuckDB memory per query now shrinks to fit the budget (it spills to disk) instead of planning 1 GB
  per query in a 1.5 GB pod.

An honest limit: in run B the peak still passed 300 MB, because work already let in finishes and 300 MB is close to
what the process needs at rest. In a real pod the 85 % line leaves 15 % for that work; give each web pod at least
1–2 GB (the shipped manifests ask for 2 GB and allow 8 GB).

---

## 6. Kubernetes and Docker: what to set

* **Set a memory limit** on every web and worker container (`resources.limits.memory`, compose `mem_limit`). The
  service reads it; without one it uses the machine's memory as the limit.
* **Keep request close to limit** for web pods (`requests.memory` near `limits.memory`) so the node is not
  overcommitted: a node that runs out of memory kills pods that are within their own limits.
* **Scale on load**: the HorizontalPodAutoscaler in `deploy/kubernetes/web.yaml` adds web pods on CPU; with load
  shedding, a pod that is full answers 503 quickly instead of growing, and `/ready` moves new people elsewhere.
* **Imports on workers**: run dataset refreshes on worker instances (`REPORTING_ROLE=worker`) so a large import never
  shares memory with people's dashboards.
* **Watch** Admin → Capacity: memory %, heavy requests, requests turned away. Many 503s for a long time mean the
  instance is too small or there are too few instances.

---

## 7. Tests

* `tests/test_tokens.py` — the access/refresh pair, rotation, reuse = theft, parallel requests, sign-out, new
  password, bad tokens.
* `tests/test_overload.py` — cgroup CPU and memory, the budget on a big node, heavy vs light requests, shedding,
  readiness, the size limit of Query answers.
* `tests/test_account_requests.py` — the form token (missing, made up, used twice, too fast), the hidden field,
  the same details kept once, a rejected person the same day, the limit for everyone and one admin e-mail.
* `tests/test_password_recovery.py` — the same for "Forgot password": token, hidden field, one code per account
  every 2 minutes and 5 a day, the limit for everyone, and a short counter that never trims a long one.
* `tools/stress_test.py` — the crash test above.
