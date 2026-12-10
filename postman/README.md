# Postman: every API of Analysis

| File | What it is |
|---|---|
| `Reporting-Service.postman_collection.json` | 299 requests in 19 folders (incl. the public API, embedding, analytics and the Query workspace; only the system-database switch is left out, because it changes where the server keeps its data), in an order that runs end to end (create → use → clean up). Every request checks its status; IDs, the API key and links are passed on through environment variables. |
| `Local.postman_environment.json` | Your own machine. Fill in `password` and `adminToken`; the rest has local defaults. |
| `Staging.postman_environment.json` | A test server: the same variables; change `baseUrl` and fill in the login. |
| `Production.postman_environment.json` | The real server: the same variables. `stage` is `production` and `allowChanges` is `false`, so every request that changes something is skipped and only reads are sent. |

Passwords, tokens and keys are always empty in these files: type them in Postman, under **Current value**.

Regenerate them after changing the API: `python tools/postman/build_collection.py`.

## In Postman

Admins can also download both files from the running server: **Admin → API & Postman** (the environment comes with
that server's address and their username filled in).


1. **Import** both files (File → Import).
2. Choose the environment **Reporting Service — local** and fill in:
   * `baseUrl` — e.g. `http://127.0.0.1:8000`
   * `username` / `password` — a super admin (during first setup: the one `python -m backend.app.setup` printed)
   * `adminToken` — `REPORTING_ADMIN_TOKEN` (for the token-based report requests)
   * `mongoUri` — a MongoDB the server can reach (default `mongodb://127.0.0.1:27017`)
3. Create the demo data once: `python tools/postman/seed_demo.py` (database `rs_postman_demo`, 5 orders).
4. Run the whole collection (**Run collection**) or single requests. Everything it creates is named
   `PM_…` / `pm_…` / `Postman` and is deleted in the last folder ("Clean up").

## From the command line (Newman, the Postman runner)

```bash
npx newman run postman/Reporting-Service.postman_collection.json -e postman/Local.postman_environment.json --env-var password=… --env-var adminToken=…
```

Last full run (Newman 6, 2026-11-25, a fresh server with the demo data): 299 requests, 299 test scripts, 363 checks, 0 failures.

Folder **05b Query workspace** browses `pm_mongo` like the /query page: collections, find (filter, projection, sort), an
aggregation with its shell code and fields. A writing stage ($out) is refused. The two SQL requests answer 422 because
the demo adapter is MongoDB; point them at a SQL adapter to see schemas, tables, keys and rows.

Folder **07b My account and forgotten passwords** signs in as `pm_runner` (My account, team chat), asks for a password
reset as a visitor, approves it as `{{username}}` and uses the one-time link once. It ends signed in as `{{username}}`
again, so run it as part of the collection. The old Run reports page `/ui` now only redirects to `/`.

Folder **12c Analytics** imports the demo orders into two datasets, relates them, builds a dashboard and queries it with the
session and with the API key. It also opens the dashboard on the Report Server, downloads it as a `.mdash` file and
uploads it again (the datasets are reused), and uses the Admin → Analytics calls (import now, schedule, owner, clean-up). The import runs in the background: the request "Wait until both datasets are ready" repeats
itself (up to 30 times, a second apart) until both are ready, so run it as part of the collection, not on its own.
The signed-in user needs the Analytics right plus Designer or Admin (a super admin has all of them).

Folder **12e Automations and flows** (Admin) creates an automation (a signed webhook for `report.published` in the
folder Postman), pauses it, makes a new secret, sends a test call and reads the deliveries. The test call goes to
`https://example.org/pm-hook`, which does not take it, so its answer is `"ok": false` (point the URL at your own
receiver, for example n8n, to see a real delivery). Then it creates a flow started by the Postman API key: it runs
PM_ORDERS for the branch in the request body and checks that rows came back. The flow is run by hand, started from
outside with `POST /api/v1/flows/{id}/trigger` (202), refused when the flow is unknown (404) or paused (409), and deleted.

Note: `Health` may answer **503** when the server's default data adapter (`MONGODB_URI`) is not configured;
the service itself is up. Do not run the collection against production: it creates and deletes reports, a user,
an API key and a data adapter.

## Many downloads at once (load test)

Folder **12d Many downloads at once** runs the same report as CSV, Excel and PDF:

* **Run now** requests wait for the file in the answer. Run the folder with the Collection Runner and set
  *Iterations* (e.g. 20) to send that many runs; or press Send repeatedly on one request.
* **Deliver later** requests send the header `X-Deliver: later`. The server answers at once with `202` and a
  ticket (`delivery.id`), makes the file in the background — when every place for reports is taken it waits in a
  queue instead of answering 429/503 — and you collect it from `GET /api/deliveries/{id}/file`
  (`409` while it is still being made). `GET /api/deliveries` lists your tickets. The header works on
  `/generate/{id}.{format}`, `/api/v1/reports/{id}/run`, `/api/server/reports/{id}/run`,
  `/api/admin/reports/{id}/run`, `/api/admin/drafts/run` and `/api/admin/designer/render`.
  Only the caller that asked (same API key or session) can collect a file; files are kept for 60 minutes
  (`REPORTING_DELIVERY_KEEP_MINUTES`).

From the command line, many at the same time with timings per format:

```bash
python tools/load_test.py --key <API key> --report PM_ORDERS --param Branch=KHI --formats csv,xlsx,pdf --hits 20 --concurrency 10
python tools/load_test.py --key <API key> --report PM_ORDERS --param Branch=KHI --hits 50 --concurrency 25 --later
```

Many people and many keys at once (users signing in, Designer previews, Report Server runs, dashboards, Query and
API-key calls by URL, growing from 10 to 1000 users) plus a security scan: `tools/sanity_test.py`, see TESTING.md → 12.
