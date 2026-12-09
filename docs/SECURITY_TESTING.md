# Security testing, Round 4 (2026-12-01)

Grey-box testing: the code was read, and every route was called as a stranger and as accounts with one right each.
This ran in the test service and on a scratch server; no real server and no real data were used.

## What was tested

| Area | How | Result |
|---|---|---|
| Every route without a sign-in | all routes called (existing test `test_every_route_refuses_a_caller_without_a_sign_in`; new routes are included automatically) | refused: 401 / 403 / sign-in page |
| Every route, with one right each | none, runner, server, query, analytics, designer, python, pipelines; each called every route | no account without the Admin right reaches users, logs, API keys, automations, flows, limits or the system database. Data sources stay limited to the account's own area |
| New routes of Round 4 | automations, flows, `/api/v1/flows/{id}/trigger` | Admin only; the trigger needs an API key that the flow allows (another key gets 404, as for a missing flow) |
| Sign-in | code and live | lock after failed sign-ins (per account and per computer). The session cookie is `HttpOnly`, `SameSite=Strict` and `Secure` behind https, and scripts cannot read it |
| CSRF / clickjacking | headers, cookie | `SameSite=Strict`; `X-Frame-Options: SAMEORIGIN`; CSP `frame-ancestors` for embeds only |
| XSS | the two places that insert HTML (`safeMarkupHtml`) | allowlist of tags, attributes and styles (no `url()`), and the CSP allows only the site's own scripts |
| Injection | Mongo and SQL | SQL values are bound, in a read-only transaction. Mongo values become typed values, never operators. `$where`, `$function`, `$out`, `$merge` and system collections are refused. Values starting with `=`, `+`, `-` or `@` cannot run as formulas in Excel/CSV exports |
| Secrets | API responses | webhook and flow secrets are shown once and never listed; secrets are encrypted at rest with `REPORTING_SECRETS_KEY` |
| Outgoing calls (SSRF) | data sources, webhooks, automations, flows, deliveries | **found and fixed:** see 1 below |
| Flows started by another tool | API key with folder limits | **found and fixed:** see 2 below |

## Found and fixed

1. **Cloud metadata through a data source (SSRF), medium.**
   - **Problem:** a user with only the Report Server or Query right may add data sources. A ClickHouse or
     Elasticsearch source pointed at `http://169.254.169.254` made the server call the cloud metadata service and
     show the first line of its answer in the error. Redirects were followed too. On a cloud machine that answer
     can be the machine's own credentials.
   - **Fix:** `backend/app/security/outbound.py`. Link-local and metadata addresses (`169.254.0.0/16`, `fe80::/10`,
     `fd00:ec2::254`, `metadata.google.internal`, …) are refused for data sources, webhooks, automations, flows and
     deliveries, even with `REPORTING_WEBHOOK_ALLOW_PRIVATE=true`. HTTP data sources no longer follow redirects.
     Databases and tools on the own network still work.
2. **Flows started by another tool could leave the key's folders, medium.**
   - **Problem:** a flow runs its reports as the administrator who saved it. An API key limited to *General* could
     start a flow that ran, and e-mailed out, an *HR* report.
   - **Fix:** a flow started through `/api/v1/flows/{id}/trigger` runs only reports in that key's folders. The step
     fails with "the API key that started the flow may not run reports in this folder". Run by hand, on a schedule
     or by an event, a flow is unchanged.

Tests: `tests/test_security_round4.py`.

## Known and accepted

- **Webhook DNS:** the address is checked just before each call. A host whose DNS answer changes between that
  check and the connection (DNS rebinding) is not fully excluded. Metadata addresses are refused at both points.
- **Database hosts are not limited.** Users with the data-source right choose database hosts on purpose; only
  metadata addresses are refused.
- **E-mail addresses taken from a trigger:** a flow whose e-mail step takes its addresses from the caller
  (`{{trigger.body.to}}`) sends files where the caller says. Only an administrator can build such a flow, and only
  for reports in the key's folders (fix 2). Use fixed addresses when that is not wanted.
- **`/api/team/users`:** shows every signed-in account the user names of active accounts, for the team chat. It
  shows no e-mail addresses and no rights.

# Security testing, Round 11 (2026-12-03)

## Keys in git

Every commit on every branch (122) was searched for API keys of this product, cloud and AI keys, private keys,
database addresses with a password, and long random values given to TOKEN / SECRET / PASSWORD names. **None was
found.** The matches were made-up values in docs and tests (`user:pw@host`, the CI container's throw-away admin
token, a test password). No `.env`, `data/` or secrets file was ever committed, and the Postman environment keeps
`password`, `adminToken` and `apiKey` empty.

To keep it so, `tools/secret_scan.py` does the same search:

| Command | Searches |
|---|---|
| `python tools/secret_scan.py` | the files git tracks, and new files it does not ignore |
| `python tools/secret_scan.py --staged` | what the next commit would add (use it as a pre-commit hook) |
| `python tools/secret_scan.py --history` | every added line of every commit; **CI runs this on every push and pull request** |

It shows where a finding is, with the value hidden. If a real key is ever found, revoke it first (Admin → API keys,
or at the provider), then remove it. Copies of the repository keep the old history.

## Checked again

| Area | Result |
|---|---|
| CORS | No `Access-Control-Allow-*` header on any answer. Another site's page cannot read the API with a visitor's sign-in. A preflight from another origin is refused (405). Websites use the public API from their server with an API key |
| XSS | Report text with markup goes through `safeMarkupHtml` (allowlist). Server pages escape every value (`html.escape`). The CSP allows only the site's own scripts. **New:** XML and SVG answers get the same CSP, because a browser can run a script inside them |
| `/docs`, `/redoc` | Signed-in only, as before. **New:** their own CSP allows the one CDN their viewer comes from (`cdn.jsdelivr.net`, plus its fonts) and lets the page call only this site |
| Sign-in return address | **Found and fixed:** see 3 below |
| Path traversal | `/assets/..%2f..` and encoded `..` answer 404 |
| Error answers | A broken JSON body gets "Send a valid JSON body" with no stack trace |
| Client IP behind Cloudflare | **New:** `REPORTING_CLIENT_IP_HEADER` (see DEPLOYMENT.md, "Behind Cloudflare"). The header is read only from trusted proxies, so a visitor cannot choose their own IP |

## Found and fixed

3. **Sign-in could send the user to another site (open redirect), low.**
   - **Problem:** after signing in, the page goes to `?next=`. The check refused `//evil.example` and
     `/\evil.example`, but browsers drop tabs and line breaks from an address. So
     `/login?next=/%09/evil.example` sent the signed-in user to another site, which could show a fake page
     asking for the password again.
   - **Fix:** `safeNext` (`frontend/src/shared/safeNext.js`) refuses any space, control character or backslash. It
     then reads the value as the browser would and keeps it only if it stays on this site.

## Network scan with Flan Scan (Cloudflare's open-source scanner)

`tools/flan_scan.py` runs Flan Scan (github.com/cloudflare/flan) against the servers you name. Flan uses nmap to find
open ports and the versions behind them, and matches those versions against known vulnerabilities (CVE). The report
lists each port with its CVEs and their severity.

```bash
python tools/flan_scan.py --i-own-these-hosts reports.example.com 203.0.113.10
```

- It needs git and Docker. The first run clones Flan into `.flan/` and builds its image. Reports go to
  `security-results/` (both folders are ignored by git).
- Scan only machines you own or may test (the flag is required).
- What to look for:
  - only 443 (and 80, which redirects) open on the public address;
  - no database, Redis or app port (8000) open;
  - no CVE of "high" severity on nginx or the operating system.
- Behind a Cloudflare Tunnel, the origin's public address should show no open port at all.

Not run here: this PC has no Docker. Run it from the deploy machine, or from a machine outside its network.

## "Request an account": bots and repeats

The sign-in page lets anyone ask for an account, so a script could send it thousands of times. What stops that:

| Protection | What it does |
|---|---|
| Form token | The page gets a signed token when it opens the form. A request without one, with a made-up one, or with one older than 2 hours is refused. Each token works for one request only. |
| Not too fast | A form sent less than `REPORTING_ACCOUNT_REQUEST_MIN_SECONDS` (4) after it opened is refused; people need time to fill seven fields. |
| Hidden field | A field people never see. A bot that fills every field gets the normal answer, but nothing is stored or e-mailed (audit: `user.requestDropped`). |
| Per computer | 3 requests in 10 minutes and 10 a day. |
| Everyone together | `REPORTING_ACCOUNT_REQUESTS_PER_HOUR` (30) an hour, for a bot that uses many addresses; 200 waiting at most. |
| Same details | A request with the same e-mail (`sana+x@` and `s.a.n.a@` count as `sana@`) or the same username while one waits, or within a day of a rejection, is not stored again (audit: `user.requestRepeated`). |
| E-mail to admins | At most one every 10 minutes, with the number waiting. |

Every answer that is not a field error is the same text, so a bot cannot tell what was kept. Tests: `tests/test_account_requests.py`.

## "Forgot password": bots and floods of codes

"Forgot password" also works without signing in, and it sends e-mail: a script could fill someone's inbox with codes
or the administrators' inbox with notices. What stops that:

| Protection | What it does |
|---|---|
| One-time form token | `password-help` gives a signed token for the "Forgot password" form; no token, a made-up one or one used before: refused. The page fetches a new one after each send. |
| Not too fast | Sent less than 2 seconds after the form opened (`REPORTING_FORGOT_PASSWORD_MIN_SECONDS`): refused. |
| Hidden field | A bot that fills it gets the normal answer; no code, no request, no e-mail (audit: `auth.password_reset_dropped`). |
| Per computer | 5 in 10 minutes and 20 a day. |
| Everyone together | `REPORTING_PASSWORD_RESETS_PER_HOUR` (60) an hour, for a bot on many addresses. |
| Per account | One request every 2 minutes and 5 a day: nobody's inbox can be flooded with codes; a repeat gets the normal answer and changes nothing (audit: `auth.password_reset_repeated`), so an earlier code still works. |
| E-mail to admins | At most one per account every 10 minutes. |

The answer is the same whether the account exists or not, whatever was stopped. Super admin recovery codes keep their
own limits (5 wrong per computer in 10 minutes, 5 per account in an hour). Tests: `tests/test_password_recovery.py`.

Found while adding this: every counter in the shared state was trimmed by the window of the last one counted, so a
wrong sign-in (10 minutes) also wiped the daily and hourly limits and the "form already sent" marks. Each counter now
keeps its own window (`shared_state.record_failure`).

