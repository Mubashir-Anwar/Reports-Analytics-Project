"""The deployment record: what an operator must keep to run, restore or move this service (Admin → Deployment record).

The product fills it itself, so nothing has to be copied by hand:

- the service: version, build (git commit), server, platform, the system database;
- the settings it runs with. A secret setting (token, secret, password, key) is never shown: only whether it is set
  and a short **fingerprint**, so the copy in the password manager can be checked (`python -m backend.app.deploy_record
  --fingerprint` asks for a value and prints its fingerprint, the same way);
- data sources (host, database and user, never passwords), API keys (name, owner, scopes, folders, addresses, dates,
  never the key), super admins and their recovery codes left, the limits chosen in Admin, the latest backups;
- notes the product cannot know (host names, TLS renewal date, where the backups and secrets are kept, last restore
  test), saved by a super admin;
- the history: one row per service start (`deploy_starts`), with what changed since that server's previous start.
  A changed secret is written to the audit log and raises the Monitoring alert `secret_changed` for a day.

Only super admins (or the admin token) can read it; it downloads as Markdown or PDF.
"""
from __future__ import annotations

import argparse
import getpass
import hashlib
import io
import logging
import os
import platform
import socket
import sys
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit, urlunsplit

from backend.app.constants import PROJECT_ROOT, SERVICE_VERSION

LOG = logging.getLogger("reporting.deploy")

PREFIXES = ("REPORTING_", "REPORT_", "ANALYTICS_", "AUDIT_", "SMTP_", "MONGODB_")
ALSO = ("LOG_LEVEL",)
SECRET_WORDS = ("TOKEN", "SECRET", "PASSWORD", "PASSPHRASE")
NOT_SETTINGS = {"REPORTING_SKIP_ENV_FILE"}
KEEP_STARTS = 200            # rows of history kept (every server together)
ALERT_HOURS = 24             # how long a changed secret stays a Monitoring alert
NOTES_KEY = "settings/deploy_notes.json"
NOTE_FIELDS = (
    ("hosts", "Servers and addresses", "Host names, ports, the public address, the load balancer."),
    ("tls", "TLS certificate", "Who issues it and when it must be renewed."),
    ("proxy", "Reverse proxy and service command", "Where its configuration is, how the service is started."),
    ("secretsKept", "Where the secrets are kept", "Which password manager or vault, and who can open it."),
    ("backups", "Backups", "What is backed up, how often and where (not data/exports)."),
    ("restoreTest", "Last restore test", "When a backup was last restored to check it, and by whom."),
    ("contacts", "People to call", "Database administrators, network, the owner of each API key's system."),
    ("other", "Anything else", "Firewall rules, scheduled tasks on the server, licences."),
)
NOTE_MAX = 1000

# The settings to keep safe, with why and what happens if they are lost (shown even when not set).
KEEP = (
    ("REPORTING_SESSION_SECRET", "Signs sign-ins and API-key links",
     "Set a new one: everybody signs in again and links given out stop working"),
    ("REPORTING_SECRETS_KEY", "Decrypts the data-source passwords",
     "Enter every data source's password again in Admin → Data sources"),
    ("REPORTING_ADMIN_TOKEN", "Automation with full rights",
     "Set a new one in .env and restart"),
    ("REPORTING_STORAGE_URL", "Where the service keeps its own data",
     "Reports, users and keys cannot be found"),
    ("SMTP_PASSWORD", "Sends e-mail (schedules, password codes, alerts)",
     "Ask the mail administrator for a new one"),
    ("REPORTING_METRICS_TOKEN", "Reads /metrics", "Set a new one and give it to the monitoring system"),
    ("REPORTING_ACCESS_SECRET", "Older signed links", "Make a new one and give it to the systems that use it"),
    ("REPORTING_DESIGNER_TOKEN", "Older Designer access", "Make a new one and give it to the systems that use it"),
)
WANTED = {"REPORTING_SESSION_SECRET", "REPORTING_SECRETS_KEY"}   # missing: a warning on the record

_STATE: dict[str, Any] = {"start": None}
_PRINTS: dict[str, str] = {}
_LOCK = threading.Lock()


# ------------------------------------------------------------------ secrets: set / fingerprint, never the value
def is_secret(name: str) -> bool:
    upper = name.upper()
    return (any(word in upper for word in SECRET_WORDS) or upper.endswith("_KEY") or upper.endswith("WEBHOOK_URL")
            or upper.endswith("STORAGE_URL") or upper.endswith("_URI"))


def fingerprint(value: str) -> str:
    """12 hex characters from a slow hash of the value: enough to tell two copies apart, of no use to find the value."""
    if not value:
        return ""
    key = hashlib.sha256(value.encode("utf-8")).hexdigest()
    with _LOCK:
        if key in _PRINTS:
            return _PRINTS[key]
    raw = hashlib.pbkdf2_hmac("sha256", value.encode("utf-8"), b"analysis-deployment-record-v1", 200_000, dklen=6).hex()
    found = f"{raw[:4]}-{raw[4:8]}-{raw[8:]}"
    with _LOCK:
        _PRINTS[key] = found
    return found


def without_password(url: str) -> str:
    """A URL with its password (and any query text) left out, for display."""
    try:
        parts = urlsplit(url)
    except ValueError:
        return "(not a valid address)"
    if not parts.scheme or not parts.netloc:
        return url
    host = parts.hostname or ""
    if parts.port:
        host = f"{host}:{parts.port}"
    if parts.username:
        host = f"{parts.username}@{host}"
    return urlunsplit((parts.scheme, host, parts.path, "", ""))


def secret_view(name: str) -> dict[str, Any]:
    value = os.getenv(name, "").strip()
    view: dict[str, Any] = {"name": name, "secret": True, "set": bool(value), "fingerprint": fingerprint(value)}
    if value and "://" in value:
        view["shown"] = without_password(value)      # where it points, without the password
    return view


def setting_names() -> list[str]:
    names = {name for name in os.environ if (name.startswith(PREFIXES) or name in ALSO) and name not in NOT_SETTINGS
             and os.environ[name].strip()}
    return sorted(names | {name for name, *_ in KEEP})


def settings_snapshot() -> dict[str, dict[str, Any]]:
    """Every setting of this process: the value, or for a secret only whether it is set and its fingerprint."""
    snapshot: dict[str, dict[str, Any]] = {}
    for name in setting_names():
        if is_secret(name):
            snapshot[name] = secret_view(name)
        else:
            value = os.getenv(name, "").strip()
            snapshot[name] = {"name": name, "value": without_password(value) if "://" in value else value[:300]}
    return snapshot


def shown(item: dict[str, Any] | None) -> str:
    if not item:
        return "not set"
    if item.get("secret"):
        if not item.get("set"):
            return "not set"
        return f"set · {item.get('fingerprint')}" + (f" · {item['shown']}" if item.get("shown") else "")
    return str(item.get("value", ""))


# ------------------------------------------------------------------ the service
def build_commit() -> str:
    """REPORTING_BUILD_COMMIT (set by an image build), else the checked-out commit, else ''."""
    given = os.getenv("REPORTING_BUILD_COMMIT", "").strip()
    if given:
        return given[:64]
    try:
        git = PROJECT_ROOT / ".git"
        if git.is_file():                                   # a worktree: ".git" names the real folder
            git = Path(git.read_text(encoding="utf-8").split(":", 1)[1].strip())
            git = git if git.is_absolute() else (PROJECT_ROOT / git).resolve()
        common = git
        if (git / "commondir").is_file():
            common = (git / (git / "commondir").read_text(encoding="utf-8").strip()).resolve()
        head = (git / "HEAD").read_text(encoding="utf-8").strip()
        if not head.startswith("ref:"):
            return head[:40]
        ref = head[4:].strip()
        for folder in (git, common):
            if (folder / ref).is_file():
                return (folder / ref).read_text(encoding="utf-8").strip()[:40]
        packed = common / "packed-refs"
        if packed.is_file():
            for line in packed.read_text(encoding="utf-8").splitlines():
                if line.endswith(" " + ref):
                    return line.split(" ", 1)[0][:40]
    except (OSError, IndexError):
        pass
    return ""


def server_name() -> str:
    return (os.getenv("REPORTING_INSTANCE_NAME", "").strip() or socket.gethostname())[:64]


def service() -> dict[str, Any]:
    from backend.app.routers.system import storage_label  # noqa: PLC0415
    from backend.app.storage.store import storage_settings  # noqa: PLC0415
    backend, _ = storage_settings()
    return {"version": SERVICE_VERSION, "commit": build_commit(), "server": server_name(),
            "platform": platform.platform()[:160], "python": platform.python_version(), "storage": storage_label(),
            "storageKind": backend, "startedAt": (_STATE["start"] or {}).get("startedAt")}


# ------------------------------------------------------------------ the history of starts
def _diff(before: dict[str, Any] | None, after: dict[str, Any], old: dict[str, Any] | None) -> list[dict[str, Any]]:
    changes: list[dict[str, Any]] = []
    if old:
        for field, label in (("version", "Version"), ("commit", "Build")):
            if (old.get(field) or "") != (after.get(field) or ""):
                changes.append({"name": label, "before": old.get(field) or "unknown", "after": after.get(field) or "unknown",
                                "secret": False})
    if before is None:
        return changes
    settings = after["settings"]
    for name in sorted(set(before) | set(settings)):
        was, now = before.get(name), settings.get(name)
        if shown(was) == shown(now):
            continue
        changes.append({"name": name, "before": shown(was), "after": shown(now), "secret": bool((now or was or {}).get("secret"))})
    return changes


def note_start(audit: Any = None) -> dict[str, Any]:
    """Called once when the service starts: keeps one row and remembers a changed secret for the alert."""
    from backend.app.db import entities as ent, model  # noqa: PLC0415
    about = service()
    row = {"startId": model.new_id(), "server": about["server"], "startedAt": model.now(), "version": about["version"],
           "commit": about["commit"], "platform": about["platform"], "python": about["python"], "storage": about["storage"],
           "settings": settings_snapshot(), "seq": time.time_ns()}
    db = ent.get_entities()
    earlier = _newest_first(db.find(ent.DEPLOY_STARTS, {"server": row["server"]}))
    old = earlier[0] if earlier else None
    row["changes"] = _diff((old or {}).get("settings") if old else None, row, old)
    row["secretsChanged"] = sorted({item["name"] for item in row["changes"] if item["secret"]})
    db.put(ent.DEPLOY_STARTS, row)
    stored = db.get(ent.DEPLOY_STARTS, row["startId"]) or row
    _STATE["start"] = stored
    if row["secretsChanged"]:
        LOG.warning("A secret setting changed since %s last started: %s", row["server"], ", ".join(row["secretsChanged"]))
        if audit:
            audit("deploy.secret_changed", row["server"], {"settings": row["secretsChanged"]})
    if old is None or row["changes"]:
        LOG.info("Deployment record: %s started version %s (%d change(s) since its last start)", row["server"],
                 row["version"], len(row["changes"]))
    _prune(db, ent)
    return stored


def _newest_first(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Starts newest first. Two starts can share a startedAt (a fast restart, a test): seq, taken from the clock in
    nanoseconds when the row is made, keeps them in the order they happened. Rows from before seq count as 0."""
    return sorted(rows, key=lambda item: (str(item.get("startedAt") or ""), int(item.get("seq") or 0)), reverse=True)


def _prune(db: Any, ent: Any) -> None:
    rows = _newest_first(db.find(ent.DEPLOY_STARTS))
    for item in rows[KEEP_STARTS:]:
        db.delete(ent.DEPLOY_STARTS, item["startId"])


def history(limit: int = 50) -> list[dict[str, Any]]:
    from backend.app.db import entities as ent  # noqa: PLC0415
    rows = _newest_first(ent.get_entities().find(ent.DEPLOY_STARTS))[:limit]
    return [{key: item.get(key) for key in ("startId", "server", "startedAt", "version", "commit", "platform", "python", "storage",
                                             "changes", "secretsChanged")} for item in rows]


def secret_alert(now: datetime | None = None) -> dict[str, Any] | None:
    """The Monitoring alert: a secret changed when this process started, less than ALERT_HOURS ago."""
    start = _STATE["start"]
    if not start or not start.get("secretsChanged"):
        return None
    from backend.app.db import model  # noqa: PLC0415
    at = model.parse_time(start["startedAt"])
    if (now or datetime.now(timezone.utc)) - at > timedelta(hours=ALERT_HOURS):
        return None
    return {"severity": "warning",
            "summary": f"A secret setting changed when {start['server']} started: " + ", ".join(start["secretsChanged"]),
            "detail": ["Check the new fingerprint against the password manager (Admin → Deployment record).",
                       "Changed REPORTING_SESSION_SECRET: everybody signs in again. Changed REPORTING_SECRETS_KEY: "
                       "data-source passwords cannot be read until it is put back."]}


# ------------------------------------------------------------------ notes the product cannot know
def _store() -> Any:
    from backend.app.storage.store import get_store  # noqa: PLC0415
    return get_store()


def notes() -> dict[str, Any]:
    saved = _store().read_json(NOTES_KEY) or {}
    values = saved.get("values") if isinstance(saved.get("values"), dict) else {}
    return {"fields": [{"key": key, "label": label, "help": help_text, "value": str(values.get(key, ""))}
                       for key, label, help_text in NOTE_FIELDS],
            "updatedAt": saved.get("updatedAt"), "updatedBy": saved.get("updatedBy")}


def save_notes(values: dict[str, Any], *, by: str) -> dict[str, Any]:
    if not isinstance(values, dict):
        raise ValueError("Send the notes as {field: text}")
    known = {key for key, *_ in NOTE_FIELDS}
    unknown = sorted(set(values) - known)
    if unknown:
        raise ValueError(f"Unknown note: {', '.join(unknown)}")
    current = {item["key"]: item["value"] for item in notes()["fields"]}
    for key, text in values.items():
        text = "" if text is None else str(text).strip()
        if len(text) > NOTE_MAX:
            raise ValueError(f"{dict((k, label) for k, label, _ in NOTE_FIELDS)[key]}: at most {NOTE_MAX} characters")
        current[key] = text
    from backend.app.db import model  # noqa: PLC0415
    _store().write_json(NOTES_KEY, {"values": current, "updatedAt": model.iso(model.now()), "updatedBy": by})
    return notes()


# ------------------------------------------------------------------ the whole record
def _data_sources() -> list[dict[str, Any]]:
    from backend.app.connectors.profiles import _profile_credentials, load_connection_profiles  # noqa: PLC0415
    found = []
    for profile in load_connection_profiles():
        try:
            uri, database = _profile_credentials(profile)
        except Exception:  # noqa: BLE001 - an unreadable secret must not stop the record
            uri, database = "", profile.get("database", "")
        place = without_password(uri) if "://" in uri else ("a file" if uri else "not configured")
        found.append({"id": profile["id"], "name": profile["name"], "type": profile.get("type", ""), "where": place,
                      "database": database, "area": profile.get("area", "") or "every part",
                      "kept": "private local file (encrypted)" if profile.get("storage") == "file" else
                      f"environment: {profile.get('uriEnv', '')}"})
    return found


def _api_keys() -> list[dict[str, Any]]:
    from backend.app.security import api_keys  # noqa: PLC0415
    keys = []
    for item in api_keys.load_keys():
        view = api_keys.key_view(item)
        keys.append({"name": view["name"], "owner": view.get("owner") or view.get("createdBy") or "",
                     "scopes": "all" if view.get("allScopes") else ", ".join(view.get("scopes") or []),
                     "folders": ", ".join(view.get("folders") or []) or "all", "addresses": ", ".join(view.get("allowedIps") or []) or "any",
                     "createdAt": view.get("createdAt"), "expiresAt": view.get("expiresAt"), "lastUsedAt": view.get("lastUsedAt"),
                     "rotatedAt": view.get("rotatedAt"), "disabled": bool(view.get("disabled"))})
    return keys


def _super_admins() -> list[dict[str, Any]]:
    from backend.app.security import recovery  # noqa: PLC0415
    from backend.app.security.users import is_super_admin, load_users  # noqa: PLC0415
    found = []
    for user in load_users():
        if not is_super_admin(user):
            continue
        try:
            left = recovery.codes_state(str(user.get("userId", "")))["left"] if user.get("userId") else 0
        except Exception:  # noqa: BLE001
            left = 0
        found.append({"username": user["username"], "disabled": bool(user.get("disabled")), "codesLeft": left})
    return sorted(found, key=lambda item: item["username"].casefold())


def _limits() -> list[dict[str, Any]]:
    from backend.app import limits  # noqa: PLC0415
    return [{"key": item["key"], "label": item["label"], "value": item["value"], "unit": item["unit"],
             "source": "Admin" if item["source"] == "admin" else ".env"}
            for item in limits.describe()["limits"] if item["source"] != "default"]


def _backups() -> dict[str, Any]:
    from backend.app.db import recovery  # noqa: PLC0415
    try:
        items = recovery.list_backups()[:5]
        folder = str(recovery.backup_dir())
    except Exception:  # noqa: BLE001
        items, folder = [], ""
    return {"folder": folder, "latest": [{"name": Path(item["path"]).name, "createdAt": item["createdAt"], "bytes": item["bytes"],
                                          "reason": item["reason"], "version": item["serviceVersion"]} for item in items]}


def _warnings(record: dict[str, Any]) -> list[str]:
    found = []
    missing = [item["name"] for item in record["secrets"] if item["name"] in WANTED and not item["set"]]
    if missing:
        found.append(f"Not set: {', '.join(missing)}. Set them and keep them in the password manager.")
    active = [item for item in record["superAdmins"] if not item["disabled"]]
    if len(active) < 2:
        found.append("Fewer than two active super admins: make a second one, so a lost password never locks you out.")
    if any(item["codesLeft"] == 0 for item in active):
        found.append("A super admin has no recovery codes: they make them in My account → Recovery codes.")
    latest = record["backups"]["latest"]
    if not latest:
        found.append("No backup in the backup folder yet.")
    else:
        from backend.app.db import model  # noqa: PLC0415
        try:
            age = datetime.now(timezone.utc) - model.parse_time(latest[0]["createdAt"])
            if age > timedelta(days=7):
                found.append(f"The latest backup is {age.days} days old.")
        except (TypeError, ValueError):
            pass
    empty = [item["label"] for item in record["notes"]["fields"] if item["key"] in ("tls", "secretsKept", "backups", "restoreTest")
             and not item["value"]]
    if empty:
        found.append(f"Notes still empty: {', '.join(empty)}.")
    return found


def record() -> dict[str, Any]:
    from backend.app.db import model  # noqa: PLC0415
    keep = []
    for name, why, if_lost in KEEP:
        keep.append(secret_view(name) | {"why": why, "ifLost": if_lost})
    keep_names = {name for name, *_ in KEEP}
    result = {
        "generatedAt": model.iso(model.now()), "service": service(), "secrets": keep,
        "settings": [item for name, item in settings_snapshot().items() if name not in keep_names],
        "limits": _limits(), "dataSources": _data_sources(), "apiKeys": _api_keys(), "superAdmins": _super_admins(),
        "backups": _backups(), "notes": notes(), "history": history(),
    }
    result["warnings"] = _warnings(result)
    return result


# ------------------------------------------------------------------ downloads
def _md_cell(value: Any) -> str:
    text = "" if value is None else str(value)
    return text.replace("|", "\\|").replace("\n", " ") or "—"


def _md_table(head: list[str], rows: list[list[Any]]) -> list[str]:
    if not rows:
        return ["(none)", ""]
    lines = ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
    lines += ["| " + " | ".join(_md_cell(cell) for cell in row) + " |" for row in rows]
    return lines + [""]


def sections(data: dict[str, Any]) -> list[tuple[str, list[str], list[list[Any]], str]]:
    """The record as (title, header, rows, note) blocks: the Markdown and the PDF are made from the same list."""
    s = data["service"]
    blocks = [
        ("Service", ["", ""], [["Version", s["version"]], ["Build (commit)", s["commit"] or "unknown"], ["Server", s["server"]],
                               ["Platform", s["platform"]], ["Python", s["python"]], ["System database", s["storage"]],
                               ["This server started", s["startedAt"] or "—"]], ""),
        ("Secrets to keep", ["Setting", "Set", "Fingerprint", "Why", "If lost"],
         [[i["name"], "yes" if i["set"] else "no", i["fingerprint"] or "—", i["why"], i["ifLost"]] for i in data["secrets"]],
         "Values are never shown. Check a copy: python -m backend.app.deploy_record --fingerprint"),
        ("Other settings", ["Setting", "Value"], [[i["name"], shown(i)] for i in data["settings"]], ""),
        ("Limits chosen", ["Limit", "Value", "From"], [[i["label"], f"{i['value']} {i['unit'] or ''}".strip(), i["source"]]
                                                      for i in data["limits"]], "Limits not listed use their defaults."),
        ("Data sources", ["Name", "Type", "Where", "Database", "Password kept in", "Parts"],
         [[i["name"], i["type"], i["where"], i["database"], i["kept"], i["area"]] for i in data["dataSources"]], ""),
        ("API keys", ["Name", "Owner", "Scopes", "Folders", "Addresses", "Created", "Expires", "Last used"],
         [[i["name"] + (" (disabled)" if i["disabled"] else ""), i["owner"], i["scopes"], i["folders"], i["addresses"],
           (i["createdAt"] or "")[:10], (i["expiresAt"] or "never")[:10], (i["lastUsedAt"] or "never")[:10]] for i in data["apiKeys"]],
         "The keys themselves are only on the systems that use them."),
        ("Super admins", ["User", "Recovery codes left", "State"],
         [[i["username"], i["codesLeft"], "disabled" if i["disabled"] else "active"] for i in data["superAdmins"]], ""),
        ("Backups", ["File", "Made", "Size", "Why", "Version"],
         [[i["name"], i["createdAt"], f"{i['bytes'] / 1_048_576:.1f} MB", i["reason"], i["version"]] for i in data["backups"]["latest"]],
         f"Folder: {data['backups']['folder'] or '—'}"),
        ("Notes", ["", ""], [[i["label"], i["value"] or "—"] for i in data["notes"]["fields"]], ""),
        ("History of starts", ["Started", "Server", "Version", "Changes"],
         [[i["startedAt"], i["server"], i["version"], "; ".join(f"{c['name']}: {c['before']} → {c['after']}" for c in i["changes"] or [])
           or "—"] for i in data["history"][:30]], ""),
    ]
    return blocks


def markdown(data: dict[str, Any]) -> str:
    lines = [f"# Deployment record — {data['service']['server']}", "",
             f"Made {data['generatedAt']} by Analysis {data['service']['version']}. Keep it in the password manager or a "
             "restricted wiki, never in Git, e-mail or chat.", ""]
    if data["warnings"]:
        lines += ["## Needs attention", ""] + [f"- {item}" for item in data["warnings"]] + [""]
    for title, head, rows, note in sections(data):
        lines += [f"## {title}", ""]
        if head == ["", ""]:
            lines += [f"- **{_md_cell(key)}**: {_md_cell(value)}" for key, value in rows] + [""]
        else:
            lines += _md_table(head, rows)
        if note:
            lines += [note, ""]
    return "\n".join(lines)


def pdf(data: dict[str, Any]) -> bytes:
    from xml.sax.saxutils import escape  # noqa: PLC0415

    from reportlab.lib import colors  # noqa: PLC0415
    from reportlab.lib.pagesizes import A4, landscape  # noqa: PLC0415
    from reportlab.lib.styles import getSampleStyleSheet  # noqa: PLC0415
    from reportlab.lib.units import mm  # noqa: PLC0415
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle  # noqa: PLC0415

    out = io.BytesIO()
    styles = getSampleStyleSheet()
    small = styles["BodyText"].clone("small", fontSize=8, leading=10)
    doc = SimpleDocTemplate(out, pagesize=landscape(A4), leftMargin=14 * mm, rightMargin=14 * mm, topMargin=14 * mm,
                            bottomMargin=14 * mm, title=f"Deployment record — {data['service']['server']}")
    story: list[Any] = [Paragraph(escape(f"Deployment record — {data['service']['server']}"), styles["Title"]),
                        Paragraph(escape(f"Made {data['generatedAt']} by Analysis {data['service']['version']}. Keep it in the "
                                         "password manager or a restricted wiki, never in Git, e-mail or chat."), small),
                        Spacer(1, 6)]
    if data["warnings"]:
        story.append(Paragraph("Needs attention", styles["Heading2"]))
        story += [Paragraph(escape("• " + item), small) for item in data["warnings"]]
    width = landscape(A4)[0] - 28 * mm
    for title, head, rows, note in sections(data):
        story.append(Paragraph(escape(title), styles["Heading2"]))
        if not rows:
            story.append(Paragraph("(none)", small))
            continue
        body = [[Paragraph(escape(str(cell if cell is not None else "")), small) for cell in row] for row in rows]
        if head != ["", ""]:
            body.insert(0, [Paragraph(f"<b>{escape(cell)}</b>", small) for cell in head])
        count = len(rows[0])
        table = Table(body, colWidths=[width / count] * count, repeatRows=1 if head != ["", ""] else 0)
        table.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#C9CED6")), ("VALIGN", (0, 0), (-1, -1), "TOP")]
                                  + ([("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#EEF1F5"))] if head != ["", ""] else [])))
        story.append(table)
        if note:
            story.append(Paragraph(escape(note), small))
    doc.build(story)
    return out.getvalue()


# ------------------------------------------------------------------ command line
def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Deployment record of this server")
    parser.add_argument("--fingerprint", action="store_true",
                        help="ask for a secret (not shown) and print its fingerprint, to compare with Admin → Deployment record")
    parser.add_argument("--markdown", metavar="FILE", help="write the whole record as Markdown")
    args = parser.parse_args(argv)
    if args.fingerprint:
        value = getpass.getpass("Secret (not shown): ").strip()
        print(fingerprint(value) if value else "(empty)")
        return 0
    if args.markdown:
        from backend.app.security.secrets import load_local_env_file  # noqa: PLC0415
        load_local_env_file()
        Path(args.markdown).write_text(markdown(record()), encoding="utf-8")
        print(f"Written {args.markdown}")
        return 0
    parser.print_help()
    return 1


if __name__ == "__main__":
    sys.exit(main())
