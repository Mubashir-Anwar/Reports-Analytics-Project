# Automations: n8n, Zapier, Make and your own server

Two directions:

| Direction | How | Where |
|---|---|---|
| Something happened here → tell another tool | an **automation**: a signed webhook | Admin → Automations |
| Another tool → run a report here | an **API key** and the public API v1 | Admin → API keys |

## Outgoing: automations

An administrator adds an automation with:

- a **name**,
- the **webhook URL** the other tool gives you (an n8n *Webhook* node, *Webhooks by Zapier → Catch Hook*, a Make
  *Custom webhook*, or your own server),
- the **events** it wants,
- optionally **server folders**. Only reports in those folders (and their sub-folders) count; events that have no
  folder, such as alerts, then do not go to it.

When the automation is added, its **signing secret** (`whsec_…`) is shown **once**. **New secret** makes another
one, and the old one stops working at once. The secret is kept in the secrets table, encrypted when
`REPORTING_SECRETS_KEY` is set. So is the webhook's address, because whoever knows it can send to it: afterwards only its
host and six letters are shown. To change the automation leave it as it is; to change the address paste the whole new one.

### Events

| Event | When | `data` |
|---|---|---|
| `report.run.succeeded` | a report ran: on the server, by the API, a schedule, an embed or `/generate` | runId, reportId, title, folder, format, channel, by, byType, rowCount, durationMs |
| `report.run.failed` | such a run failed | the same, plus error |
| `report.published` | a report was published to the server | reportId, title, folder, by, replaced |
| `schedule.delivery.failed` | a schedule could not send its file (e-mail, SFTP, API, folder) | scheduleId, runId, reportId, title, folder, target, label, result |
| `dataset.refresh.succeeded` / `dataset.refresh.failed` | an Analytics dataset refresh | dataset, title, folder, rowCount, durationMs (error) |
| `alert.raised` | a monitoring alert started (`state: firing`) or ended (`resolved`) | alert, state, severity, summary, detail, instance |
| `automation.test` | **Send a test** on the Admin page | automation, message |

Runs inside the Designer (preview and test runs) do not send events. **Values of report parameters are never sent.**

### The call

```
POST <webhook URL>
Content-Type: application/json
X-Reporting-Event: report.run.failed
X-Reporting-Delivery: dlv_3f9c…          the same id on the retry: drop repeats
X-Reporting-Timestamp: 1796126000
X-Reporting-Signature: sha256=<hex HMAC-SHA256(secret, "<timestamp>.<raw body>")>

{"event": "report.run.failed", "id": "evt_…", "at": "2026-12-01T10:00:00+00:00",
 "data": {"reportId": "DAILY_SALES", "folder": "Finance", "error": "…", …}}
```

The receiver checks the signature, and that the timestamp is recent (within 5 minutes), before it trusts the call.
In Node (also in an n8n *Code* node):

```js
const crypto = require('crypto');
const expected = 'sha256=' + crypto.createHmac('sha256', SECRET).update(timestamp + '.' + rawBody).digest('hex');
const ok = crypto.timingSafeEqual(Buffer.from(expected), Buffer.from(signature))
  && Math.abs(Date.now() / 1000 - Number(timestamp)) < 300;
```

In Python:

```python
import hashlib, hmac, time
expected = "sha256=" + hmac.new(secret.encode(), f"{timestamp}.".encode() + raw_body, hashlib.sha256).hexdigest()
ok = hmac.compare_digest(expected, signature) and abs(time.time() - int(timestamp)) < 300
```

### How sending works

- Sending never slows down the action. Events go into a queue (at most 1,000 waiting) and three background
  workers send them.
- Each call has a 5-second time-out and does not follow redirects. A failed call is tried once more after
  10 seconds.
- URLs that resolve to internal addresses (private, loopback, link-local) are refused unless
  `REPORTING_WEBHOOK_ALLOW_PRIVATE=true`. Use that setting for a tool on your own network, such as a local n8n.
- Every attempt is kept in the automation's **Log** (the last 100), and the list shows the last result.
- **Pause** stops the events without deleting the automation.
- At most 50 automations.

## Incoming: a tool runs a report here

Make an **API key** for the tool (Admin → API keys). You can limit it to folders and addresses.

**n8n**: an *HTTP Request* node.
**Zapier**: *Webhooks by Zapier → POST* (or *Custom Request*).

Big reports run in the background:

```
POST https://<server>/api/v1/reports/DAILY_SALES/jobs
X-API-Key: mrk_…
Content-Type: application/json

{"format": "xlsx", "parameters": {"StartDate": "2026-12-01"}}
→ 202 {"job": {"id": "…", "status": "queued"}}
```

To know when the job is done, use either of these:

- set the API key's **Webhook** (event `job.finished`, signed the same way), or
- poll `GET /api/v1/jobs/<id>`.

Then download the file with `GET /api/v1/jobs/<id>/file`, using the same key.

Small reports: `POST /api/v1/reports/<ID>/run` with `{"format": "pdf", "parameters": {…}}` answers with the file
at once.

### Example: a Zapier flow

1. Trigger: *Schedule by Zapier*, every Monday.
2. *Webhooks by Zapier → POST* to `/api/v1/reports/WEEKLY/run`, with the header `X-API-Key`.
3. *Gmail → Send email*, with the file attached.

### Example: an n8n flow

1. *Webhook* node: its URL is the automation URL; the event is `report.run.failed`.
2. *Code* node: check the signature (above).
3. *Slack* node: post `{{$json.data.title}} failed: {{$json.data.error}}`.
