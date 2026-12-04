# Ask AI, MCP and Create view

## Ask AI

An assistant in the navigation bar (the sparkle button) for accounts with the **Ask AI** right. It runs on a model
your organisation hosts itself, so questions and data stay on your network.

**Set it up (Admin → AI & MCP):**

1. Run a model server, for example Ollama (`ollama pull llama3.1`, address `http://127.0.0.1:11434`), or any server
   with the OpenAI-style chat API (LM Studio, llama.cpp server, vLLM: address like `http://127.0.0.1:1234`).
2. Choose the server type, the address and the model. Pick a model that supports tool calling.
3. Add a key only if the server asks for one. It is stored with the other secrets (encrypted when
   `REPORTING_SECRETS_KEY` is set) and is never shown again.
4. Turn Ask AI on, save, and click **Test the model**.
5. Give people the **Ask AI** right in Users & rights.

**What it may look at.** The assistant answers with tools, and it gets only the tools of the person asking:

| Tool | Right | What it does |
|---|---|---|
| list_reports, describe_report, report_data | Run reports | The reports this person may run (folder permissions), at most 200 rows |
| list_data_sources, list_tables, run_sql, mongo_find, mongo_aggregate | Query | The Query databases, read-only, at most 200 rows |
| list_users | Admin | Accounts and their rights (no passwords) |
| list_datasets, dataset_rows, analytics_query, list_dashboards, describe_dashboard | Analytics | Datasets and dashboards in folders this person may see; numbers like a chart (group by, sum, count …) |
| list_pipelines, pipeline_history | Pipelines + Analytics | Pipelines, their last runs, errors and steps |
| list_drafts, describe_draft, list_designer_sources | Designer (or Admin) | Draft reports in the Designer workspace: data source, query, columns, bands, ready to publish or not |
| list_schedules, list_runs | Report Server | This person's schedules and runs (an administrator sees everybody's) |
| Outside MCP tools | The rights Admin chose for that server | See below |

Every tool checks the right again when it runs. A model that names a tool or a report the person may not use gets
"refused", and the person sees that under the answer. Every question goes in the audit trail as `ai.ask`, with the
tools it used. The question and the data are not stored there. A report run by the assistant is in the run log with
channel `ai`.

**Changes: only after Yes.** The assistant never changes anything itself. When someone asks for a change, it
proposes one, and Ask AI shows it as a card: what will happen, the details, and **Yes, do it** / **No**. Only Yes
sends the request, from that person's own browser to the same endpoint the app's own button uses. So the rights and
folder permissions are checked again at that moment, and the change is in the audit trail under their name (for
example `analytics.dashboard.created`). Pressing No changes nothing. Either way the answer goes back into the chat,
so the next question knows what was done.

| Proposal | Right | What Yes does |
|---|---|---|
| propose_dashboard | Analytics | A new dashboard with the proposed visuals |
| propose_add_tiles | Analytics (own dashboard, or Admin) | Adds visuals below the ones already there |
| propose_refresh_dataset | Analytics + Designer or Admin (Python / Pipelines for those datasets) | Imports the data again |
| propose_run_pipeline | Pipelines + Analytics (Python scripts for a Python step) | Runs the pipeline now |
| propose_draft | Designer (or Admin) | Saves a new draft report (data source, query, columns); nothing is published |
| propose_publish | Designer (or Admin) + Manage on the folder | Publishes a draft to the Report Server |
| propose_background_run | Report Server | Makes a report's file in the background (under Server → Runs) |
| propose_schedule_on_off, propose_run_schedule | Report Server (designer or administrator account) | Pauses / turns on a schedule, or runs it now |

The audit trail ties the three steps together with the proposal's id: `ai.ask` lists the proposals made,
`ai.proposal.yes` / `ai.proposal.no` records the person's answer, and the change's own event carries `aiProposal`.
Who sees which data, what is sent to the model server, and how to follow a change are explained for administrators
in [AI_AND_DATA_ACCESS.md](AI_AND_DATA_ACCESS.md).

At most 5 changes are proposed per question. Proposals are never offered to API keys or the MCP server below:
there is nobody there to press Yes.

**Settings.** *Steps per question* is how many rounds of tool calls one question may use (1-12). *Time-out* is per
call to the model server.

## Outside MCP servers (the assistant uses their tools)

Admin → AI & MCP → **Add an MCP server**: a name, its address (Streamable HTTP), an optional token (sent as
`Authorization: Bearer`) and **who may use its tools** (one or more rights). Its tools are named
`<server>__<tool>` for the model. **Test** connects and lists them. A server that cannot be reached is left out of
that answer, and the person sees a note.

## This service as an MCP server

Outside AI tools that speak MCP can list and run reports at `https://<your server>/mcp` with an API key from
Admin → API keys:

```json
{ "mcpServers": { "reports": { "type": "http", "url": "https://reports.example.com/mcp",
  "headers": { "Authorization": "Bearer mrk_…" } } } }
```

* The tools are list_reports, describe_report and report_data, within the key's folders, rate limit, allowed
  addresses and expiry.
* Calls go in the run log (channel `ai`) and the audit trail (`ai.mcp.call`).
* The endpoint answers JSON (no event stream). Switch it off in Admin → AI & MCP.

## Query → Create view

In the Query workspace, a SQL tab or a MongoDB aggregation can become a **view in the database itself**:

* SQL: `CREATE VIEW` in PostgreSQL, MySQL / MariaDB, SQL Server and Oracle.
* MongoDB: `db.createView`.

This is the only thing Query writes. It needs:

* the **Create views** right (with Query);
* a database user that may create views;
* a confirm step that shows the exact statement.

The query must be one read-only SELECT (or a read-only pipeline: no `$out` / `$merge`) without parameters. The view
name is letters, digits and `_`. Each view is recorded in the audit trail as `query.view.created`.
