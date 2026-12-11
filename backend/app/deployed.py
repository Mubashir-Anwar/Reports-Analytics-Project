"""Who put a report or dashboard on the Report Server, and who changed it last.

One small document per item (deployed/<kind>/<hash of its ref>.json):
    deployedBy, deployedAt    the last publish, upload or copy to the server
    modifiedBy, modifiedAt    the last change of the item itself: in the Designer before it was published, or on the server
Moving an item to another folder changes neither. A report from before these documents gets its values from its
history; "" = not known. Times are ISO, in UTC."""
from __future__ import annotations

import hashlib
from typing import Any

from backend.app.db import model
from backend.app.logs import LOG
from backend.app.storage.store import get_store

ROOT = "deployed"
FIELDS = ("deployedBy", "deployedAt", "modifiedBy", "modifiedAt")
DEPLOYS = ("published", "uploaded", "copied", "saved")      # these actions put an item on the server; "moved" changes nothing


def _key(kind: str, ref: str) -> str:
    return f"{ROOT}/{kind}/{hashlib.sha256(ref.encode('utf-8')).hexdigest()[:40]}.json"


def _iso(value: Any) -> str:
    try:
        return model.iso(value) or ""
    except (ValueError, TypeError):
        return ""


def _clean(found: Any) -> dict[str, str]:
    found = found if isinstance(found, dict) else {}
    return {name: str(found.get(name) or "") for name in FIELDS}


def every() -> dict[tuple[str, str], dict[str, str]]:
    """{(kind, ref): the four values} of every item that has them."""
    try:
        rows = get_store().read_many(ROOT)
    except (OSError, ValueError):
        return {}
    return {(str(row.get("kind")), str(row.get("ref"))): _clean(row) for _key, row in rows if isinstance(row, dict)}


def read(kind: str, ref: str) -> dict[str, str] | None:
    try:
        found = get_store().read_json(_key(kind, ref))
    except (OSError, ValueError):
        return None
    return _clean(found) if isinstance(found, dict) else None


def write(kind: str, ref: str, values: dict[str, Any]) -> None:
    """A note beside the item: when it cannot be written, the item itself is still saved."""
    try:
        get_store().write_json(_key(kind, ref), {"kind": kind, "ref": ref, **_clean(values)})
    except (OSError, ValueError):
        LOG.warning("Who deployed %s could not be saved", ref)


def forget(kind: str, ref: str) -> None:
    try:
        get_store().delete(_key(kind, ref))
    except (OSError, ValueError):
        LOG.warning("Who deployed %s could not be removed", ref)


def changed(values: dict[str, str] | None, action: str, user: str, modified: tuple[str, str] | None = None) -> dict[str, str]:
    """The values after `action` by `user` now. modified = (who, when) the content was last changed, when that was
    someone or some time else (a draft that another designer saved)."""
    out, now = _clean(values), _iso(model.now())
    if action in DEPLOYS:
        out.update(deployedBy=user, deployedAt=now)
    if action != "moved":
        who, when = modified or ("", "")
        out.update(modifiedBy=who or user, modifiedAt=_iso(when) or now)
    return out


def from_history(history: list[dict[str, Any]]) -> dict[str, str]:
    """The values of a report from its history (oldest first)."""
    out = _clean(None)
    for row in history:
        action, who, when = str(row.get("action") or ""), str(row.get("user") or ""), _iso(row.get("at"))
        if action in DEPLOYS:
            out.update(deployedBy=who, deployedAt=when)
        if action in DEPLOYS or action.startswith(("edited", "restored")):
            out.update(modifiedBy=who, modifiedAt=when)
    return out


def of_report(ctx: Any, report_id: str, folder: str, known: dict[tuple[str, str], dict[str, str]] | None = None) -> dict[str, str]:
    """The four values of a published report (known = every(), for a list). A report from before is read from its
    history, else from its versions, once; then it has its own document."""
    ref = f"{folder}/{report_id}"
    found = known.get(("report", ref)) if known is not None else read("report", ref)
    if found is not None:
        return found
    values = from_history(ctx.read_history(report_id, folder))
    if not values["deployedAt"]:
        versions = [{"action": item.get("action"), "user": item.get("user"), "at": item.get("savedAt")}
                    for item in reversed(ctx.list_versions(report_id, folder))]
        older = from_history(versions)
        values = {name: values[name] or older[name] for name in FIELDS}
    write("report", ref, values)
    return values


def of_dashboard(item: dict[str, Any], known: dict[tuple[str, str], dict[str, str]]) -> dict[str, str]:
    """The four values of a dashboard: its own record knows the last change; one from before was put there by its owner."""
    found = known.get(("dashboard", item["id"])) or {}
    return {"deployedBy": found.get("deployedBy") or str(item.get("owner") or ""),
            "deployedAt": found.get("deployedAt") or _iso(item.get("createdAt")),
            "modifiedBy": str(item.get("updatedBy") or ""), "modifiedAt": _iso(item.get("updatedAt"))}
