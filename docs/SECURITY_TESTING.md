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
