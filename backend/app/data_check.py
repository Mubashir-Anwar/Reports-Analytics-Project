"""Is what the system database holds complete, and free of secrets?

    python -m backend.app.data_check              a short report
    python -m backend.app.data_check --columns    and how full every column is
    python -m backend.app.data_check --json       the same as JSON

It only reads, and it never prints a value: a problem is named by its table, its column and how often it was seen. The
exit code is 0 when nothing is wrong, 1 when something should be looked at. It uses the same settings (.env) as the
service and may run while the service does. docs/TEST_SCENARIOS.md says what each line means.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from datetime import datetime, timedelta, timezone
from typing import Any

from backend.app.db import entities as ent, get_records, model

MAX_ROWS = 100_000                 # of each record table; the newest ones
MASKED = re.compile(r"^[^*]{0,2}\*+[^*]{0,2}$")
_TEXT = (
    ("a password inside an address", re.compile(r"[a-z][a-z0-9+.-]*://[^\s/:@]+:(?!\*{2,}@)[^\s/@]+@", re.I)),
    ("a private key", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    ("a signed token", re.compile(r"\beyJ[\w-]{10,}\.eyJ[\w-]{10,}\.[\w-]{10,}")),
    ("a bearer token", re.compile(r"\bbearer\s+[A-Za-z0-9._~+/-]{16,}", re.I)),
    ("an API key of this service", re.compile(r"\bmrk_[A-Za-z0-9_-]{20,}")),
    ("a webhook secret of this service", re.compile(r"\bwhsec_[A-Za-z0-9_-]{20,}")),
)
# Names that sound secret and are not: a hash, a count, a date, the name of a limit …
_FINE = re.compile(r"hash|salt|iterations|changed|must|version|count|expires|until|_at$|At$|has[A-Z]|limit|id$|Id$|name$|Name$|type$", re.I)
# The secrets table is where they belong (checked on its own below); an author's own text is theirs: a report's
# definition has parameters called "password", a saved query has any words at all.
_SKIP_TABLES = {"secrets"}
_AUTHORS = {"definition", "querySource", "text", "design", "tiles", "columns", "description"}

# table.column -> the table and column it points to (an empty one points nowhere and is fine)
LINKS = (
    ("api_calls", "runId", "runs", "id"), ("run_files", "runId", "runs", "id"), ("run_deliveries", "runId", "runs", "id"),
    ("schedule_targets", "scheduleId", "schedules", "scheduleId"), ("schedules", "ownerId", "users", "userId"),
    ("schedules", "serverReportId", "server_reports", "serverReportId"), ("server_reports", "folderId", "folders", "folderId"),
    ("workspace_reports", "folderId", "folders", "folderId"), ("user_rights", "userId", "users", "userId"),
    ("user_group_members", "userId", "users", "userId"), ("user_group_members", "groupId", "user_groups", "groupId"),
    ("folder_permissions", "folderId", "folders", "folderId"), ("api_key_folders", "apiKeyId", "api_keys", "apiKeyId"),
    ("api_key_scopes", "apiKeyId", "api_keys", "apiKeyId"), ("api_key_networks", "apiKeyId", "api_keys", "apiKeyId"),
    ("password_resets", "userId", "users", "userId"), ("recovery_codes", "userId", "users", "userId"),
    ("automation_deliveries", "automationId", "automations", "id"), ("flow_runs", "flowId", "flows", "id"),
    ("rs_analytics_refreshes", "datasetId", "rs_analytics_datasets", "id"),
)
# Columns that must never be empty although the database would allow it: without them the row says too little.
EXPECTED = {
    "runs": ("actor", "channel", "reportId", "runType"), "requests": ("method", "path", "httpStatus", "caller"),
    "api_calls": ("caller", "endpoint", "reportId", "httpStatus"), "events": ("actor", "action", "clientIp"),
    "server_reports": ("title", "dataSourceId", "publishedBy", "publishedAt", "currentVersion"),
    "workspace_reports": ("title", "publishStatus", "createdBy", "createdAt", "updatedBy", "updatedAt"),
    "report_versions": ("action", "savedBy", "savedAt", "definition"), "report_history": ("userName", "serverReportId"),
    "users": ("email", "role", "passwordHash", "passwordSalt", "createdAt"), "user_rights": ("grantedBy", "grantedAt"),
    "schedules": ("ownerId", "serverReportId", "timeZone", "createdAt"), "api_keys": ("createdBy", "createdAt"),
    "run_files": ("sizeBytes", "createdAt"), "automations": ("createdBy", "createdAt"), "flows": ("createdBy", "createdAt"),
    "folders": ("createdAt",), "secrets": ("updatedAt",),
}


def _tables() -> dict[str, tuple[dict[str, Any], list[dict[str, Any]]]]:
    """{table: (its columns, its rows)}: the four record tables and every typed one."""
    records, db = get_records(), ent.get_entities()
    out: dict[str, tuple[dict[str, Any], list[dict[str, Any]]]] = {}
    for kind, (fields, _time) in model.RECORD_KINDS.items():
        out[kind] = (fields, records._find(kind, {}, None, None, MAX_ROWS))
    for entity in ent.ENTITIES:
        out[entity.table] = (entity.fields, db.find(entity))
    return out


def secrets_in(value: Any, name: str = "") -> list[str]:
    """What looks like a secret in a stored value; the value itself is never part of the answer."""
    if isinstance(value, dict):
        return [found for key, item in value.items() for found in secrets_in(item, str(key))]
    if isinstance(value, (list, tuple)):
        return [found for item in value for found in secrets_in(item, name)]
    if not isinstance(value, str) or not value or value.startswith("sealed:"):
        return []
    found = [what for what, pattern in _TEXT if pattern.search(value)]
    if not found and name and model.secret_name(name) and not _FINE.search(name) and not MASKED.match(value):
        found.append(f"a value called {name[:40]}")
    return found


def _secrets(tables: dict[str, tuple[dict[str, Any], list[dict[str, Any]]]]) -> Counter[str]:
    seen: Counter[str] = Counter()
    for table, (_fields, rows) in tables.items():
        if table in _SKIP_TABLES:
            continue
        for row in rows:
            for column, value in row.items():
                if column not in _AUTHORS:
                    for what in secrets_in(value, column):
                        seen[f"{table}.{column}: {what}"] += 1
    for row in tables["runs"][1]:
        for name, value in (row.get("parameters") or {}).items():
            if model.private_name(name) and value not in (None, "") and not MASKED.match(str(value)):
                seen[f"runs.parameters: {name[:40]} is not masked (a run from before version 0.4)"] += 1
    return seen


def _unsealed(rows: list[dict[str, Any]]) -> int:
    return sum(1 for row in rows if row.get("keyVersion") != "fernet-v1")


def check() -> dict[str, Any]:
    """{"ok", "problems": [...], "notes": [...], "tables": {table: {"rows", "columns": {column: percent filled}}}}"""
    tables = _tables()
    problems: list[str] = []
    notes: list[str] = []

    for what, times in sorted(_secrets(tables).items()):
        problems.append(f"Secret in plain sight: {what} ({times} row{'s' if times != 1 else ''})")
    from backend.app.security.secrets import ENCRYPTED_FORMAT, OLD_DOCUMENT  # noqa: PLC0415
    from backend.app.storage.store import get_store  # noqa: PLC0415
    aside = get_store().read_json(OLD_DOCUMENT)
    if isinstance(aside, dict) and aside.get("format") != ENCRYPTED_FORMAT:
        problems.append(f"The older secrets document ({OLD_DOCUMENT}) is readable: set REPORTING_SECRETS_KEY and start the service again")
    plain = _unsealed(tables["secrets"][1])
    if plain:
        problems.append(f"{plain} secrets are stored without encryption: set REPORTING_SECRETS_KEY and start the service again")

    for table, columns in EXPECTED.items():
        rows = tables[table][1]
        for column in columns:
            empty = sum(1 for row in rows if row.get(column) in (None, ""))
            if empty:
                notes.append(f"{table}.{column} is empty in {empty} of {len(rows)} rows")

    by_column: dict[tuple[str, str], set[str]] = {}
    for table, column, to, key in LINKS:
        if table not in tables or to not in tables:
            continue
        known = by_column.setdefault((to, key), {str(row[key]) for row in tables[to][1]})
        lost = sum(1 for row in tables[table][1] if row.get(column) not in (None, "") and str(row[column]) not in known)
        if lost:
            notes.append(f"{table}.{column}: {lost} row{'s' if lost != 1 else ''} point to a {to} row that is gone")

    day_ago = datetime.now(timezone.utc) - timedelta(days=1)
    runs = tables["runs"][1]
    stuck = [row for row in runs if row.get("status") in ("running", "queued") and model.parse_time(row["startedAt"]) < day_ago]
    if stuck:
        problems.append(f"{len(stuck)} runs have been running or waiting for more than a day")
    unfinished = [row for row in runs if row.get("status") in ("success", "failed") and not row.get("finishedAt")]
    if unfinished:
        problems.append(f"{len(unfinished)} finished runs have no finish time")
    uncounted = [row for row in runs if row.get("status") == "success" and row.get("rowCount") is None]
    if uncounted:
        notes.append(f"{len(uncounted)} successful runs have no row count")
    silent = [row for row in runs if row.get("status") == "failed" and not row.get("errorMessage")]
    if silent:
        notes.append(f"{len(silent)} failed runs do not say why")

    chain = get_records().verify_chain()
    if not chain["ok"]:
        problems.append(f"The audit log was changed or has gaps ({len(chain['problems'])} places)")

    return {"ok": not problems, "problems": problems, "notes": notes, "auditEvents": chain["events"],
            "tables": {table: {"rows": len(rows), "columns": {
                column: round(100 * sum(1 for row in rows if row.get(column) not in (None, "")) / len(rows)) for column in fields if column != "orgId"} if rows else {}}
                for table, (fields, rows) in sorted(tables.items())}}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m backend.app.data_check", description=__doc__.split("\n\n")[0])
    parser.add_argument("--columns", action="store_true", help="how full every column is")
    parser.add_argument("--json", action="store_true", help="the whole result as JSON")
    args = parser.parse_args(argv)
    from backend.app.security.secrets import load_local_env_file  # noqa: PLC0415
    load_local_env_file()                       # the same .env (system database) as the service
    found = check()
    if args.json:
        print(json.dumps(found, indent=1))
        return 0 if found["ok"] else 1
    filled = {table: info for table, info in found["tables"].items() if info["rows"]}
    print(f"{len(filled)} tables hold rows, {len(found['tables']) - len(filled)} are empty; {found['auditEvents']} audit events")
    if args.columns:
        for table, info in filled.items():
            print(f"\n{table} ({info['rows']} rows)")
            for column, percent in info["columns"].items():
                print(f"  {column:<22} {percent:>3} %")
        print()
    for line in found["problems"]:
        print(f"PROBLEM  {line}")
    for line in found["notes"]:
        print(f"note     {line}")
    if not found["problems"]:
        print("No problem found" + (" (the notes are worth a look)" if found["notes"] else ""))
    return 0 if found["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
