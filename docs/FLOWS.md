# Flows: a trigger and a chain of steps

**Admin → Flows** builds small automations without code. A flow has one **trigger** and up to 20 **steps**. The steps
run one after the other, and a failed step stops the flow.

```
When  ─▶  Run a report  ─▶  Check a value  ─▶  Send an e-mail  ─▶  Call a webhook
```

Only administrators see and change flows. A flow's reports run **as the administrator who saved it last**, with that
person's rights at the time of the run. If the account is disabled or loses the Report Server right, the report step
fails. A flow saved with the admin token runs as the built-in administrator.

## Triggers

| Trigger | Starts when | Values for the steps |
|---|---|---|
| Run by hand | **Run now** on the Admin page | `{{trigger.by}}` |
| On a schedule | every N minutes, daily, on some weekdays, monthly or once (the same choices as report schedules), in a time zone | `{{trigger.scheduledFor}}` |
| When something happens | one of the automation events (`report.run.failed`, `report.published`, `alert.raised`, …), optionally only for some server folders | `{{trigger.event}}`, `{{trigger.data.title}}`, `{{trigger.data.reportId}}`, `{{trigger.data.folder}}`, `{{trigger.data.error}}`, … |
| Called by another tool | `POST /api/v1/flows/<id>/trigger` with an **API key** that the flow allows | `{{trigger.body.<field>}}` from the JSON body |

Reports run by a flow do not start event flows again, so a flow cannot start itself in a loop. Automations
(signed webhooks) still hear about these reports.

### Called by another tool (n8n, Zapier, an own server)

```
POST https://<server>/api/v1/flows/fl_3f9c0a1b2c3d/trigger
X-API-Key: mrk_…
Content-Type: application/json

{"branch": "LHR", "to": "lahore@example.com"}
→ 202 {"runId": "fr_…", "status": "running"}
```

- The body is a JSON object of at most 64 KB.
- A key the flow does not allow gets `404`, the same answer as for a flow that does not exist.
- A paused flow answers `409`.
- The key's folders, addresses, expiry and rate limit apply as for every v1 call.
- A flow started by a key runs only reports in **that key's folders**. A *Run a report* step for another folder fails.

## Steps

| Step | Does | Gives the next steps |
|---|---|---|
| **Run a report** | runs a published report as PDF, Excel or CSV. Parameters can use values (`{{trigger.body.branch}}`) and the relative dates of schedules (`{today-1}`, `{monthStart}`, …) | `{{steps.s1.rowCount}}`, `{{steps.s1.title}}`, `{{steps.s1.runId}}`, the file |
| **Check a value** | compares two values: is, is not, contains, is more than, is less than, is empty, is not empty. Numbers are compared as numbers (`1,200 > 999`). When the check is not true, the flow **stops** (status *stopped*, not an error) | `{{steps.s2.passed}}` |
| **Send an e-mail** | sends to 1-50 addresses (values allowed), with a subject and message, optionally with the file of an earlier *Run a report* step (up to 10 MB) | — |
| **Call a webhook** | a signed POST to another tool, event `flow.step`, with the flow, run, a message and each earlier step's status and row count | — |

Every step also gives `{{steps.<id>.status}}`: ok, failed or stopped.

Other values: `{{now.date}}`, `{{now.time}}` (UTC), `{{flow.name}}`, `{{run.id}}`.

Values are only **looked up**: nothing is evaluated or run. A value that does not exist becomes empty. In the
designer, click into a box, then click a value under it to put it there.

### The webhook call

The call is the same as an automation's (see [AUTOMATIONS.md](AUTOMATIONS.md)): `X-Reporting-Event: flow.step`,
`X-Reporting-Delivery`, `X-Reporting-Timestamp` and `X-Reporting-Signature` (HMAC-SHA256 of
`"<timestamp>.<body>"`).

- The flow's **signing secret** (`whsec_…`) is shown once, when the flow is added. **New secret** in a webhook
  step's panel makes another one.
- Internal addresses are refused unless `REPORTING_WEBHOOK_ALLOW_PRIVATE=true`.

```json
{"event": "flow.step", "id": "evt_…", "at": "…",
 "data": {"flow": "Sales to n8n", "flowId": "fl_…", "runId": "fr_…", "trigger": "schedule",
          "message": "Daily sales: 120 rows", "steps": {"s1": {"status": "ok", "rowCount": 120, "title": "Daily sales"},
                                                       "s2": {"status": "ok", "passed": true}}}}
```

## Runs

- Each run is kept with every step's result and time (the last 50 per flow).
- Open a flow to see its **Runs**. The list shows the last status and, for a schedule, the next time.
- Two flows run at the same time. Others wait (at most 20); more than that are not started, and the run log says so.
- Schedules are checked by the scheduler loop every 20 seconds.
- At most 50 flows.

## Example: the daily sales file, only when there are sales

1. **When:** On a schedule, every day at 07:30, `Asia/Karachi`.
2. **Run a report:** `Finance / DAILY_SALES`, Excel, `StartDate = {today-1}`.
3. **Check a value:** `{{steps.s1.rowCount}}` is more than `0`.
4. **Send an e-mail:** to `finance@example.com`, subject `Sales {{now.date}}: {{steps.s1.rowCount}} rows`, attach `s1`.
5. **Call a webhook:** the n8n URL, message `Daily sales sent`.
