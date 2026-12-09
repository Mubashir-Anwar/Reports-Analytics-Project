"""Data adapter profiles (connections.json) and where each one's credentials come from."""
from __future__ import annotations

import os

from backend.app.constants import ADAPTER_TYPES, CONNECTION_ID_PATTERN, ENV_KEY_PATTERN
from backend.app.logs import LOG
from backend.app.security.secrets import _load_private_secrets
from backend.app.storage.files import normalize_folder_path
from backend.app.storage.store import get_store


def _profile_credentials(profile: dict[str, str]) -> tuple[str, str]:
    if profile.get("storage") == "file":
        saved = _load_private_secrets()["mongo_connections"].get(profile["id"], {})
        if not isinstance(saved, dict):
            return "", ""
        return str(saved.get("uri", "")).strip(), str(saved.get("database", profile.get("database", ""))).strip()
    return os.getenv(profile.get("uriEnv", ""), "").strip(), os.getenv(profile.get("databaseEnv", ""), "").strip()


def profile_extra(profile: dict[str, str]) -> dict:
    """The saved Advanced Connection Options (TLS files, SSH tunnel) of a data adapter (connectors/options.py)."""
    if profile.get("storage") != "file":
        return {}
    saved = _load_private_secrets()["mongo_connections"].get(profile["id"], {})
    extra = saved.get("extra") if isinstance(saved, dict) else None
    return extra if isinstance(extra, dict) else {}


DEFAULT_REMOVED = "meta/default-adapter.json"


def _env_default() -> bool:
    if not (os.getenv("MONGODB_URI", "").strip() and os.getenv("MONGODB_DATABASE", "").strip()):
        return False
    return not (get_store().read_json(DEFAULT_REMOVED) or {}).get("removed")


# The part of the product a data source belongs to: it works only there (services/adapter_areas.py).
AREAS = ("designer", "server", "analytics", "query")
AREA_NAMES = {"designer": "the Designer", "server": "the Report Server", "analytics": "Analytics", "query": "Query"}


def usable(profile: dict[str, str], area: str) -> bool:
    """May `area` use this data source? "" = one from before areas: every part may."""
    return profile.get("area", "") in ("", area)


def visible_to(profile: dict[str, str], username: str, admin: bool) -> bool:
    """Does this person see the data source? Administrators see all; others their own, shared ones and those from
    before owners (no owner)."""
    owner = str(profile.get("owner") or "")
    return admin or not owner or profile.get("shared") is True or owner.casefold() == (username or "").casefold()


def may_change(profile: dict[str, str], username: str, admin: bool) -> bool:
    """Changing or deleting: the owner or an administrator (or anyone with the part's right, for one without owner)."""
    owner = str(profile.get("owner") or "")
    return admin or not owner or owner.casefold() == (username or "").casefold()


def profiles_in(area: str) -> list[dict[str, str]]:
    return [item for item in load_connection_profiles() if usable(item, area)]


def load_connection_profiles() -> list[dict[str, str]]:
    profiles: list[dict[str, str]] = []
    raw = get_store().read_json("connections.json")
    if raw is not None:
        items = raw.get("connections", []) if isinstance(raw, dict) else []
        if not isinstance(items, list):
            raise ValueError("connections in connections.json must be an array")
        for item in items:
            if not isinstance(item, dict):
                continue
            profile = {
                "id": str(item.get("id", "")).strip(),
                "name": str(item.get("name", "")).strip(),
                # database kind: mongodb, or a SQL database run by connectors/sql.py
                "type": str(item.get("type", "mongodb")).strip().lower() if str(item.get("type", "mongodb")).strip().lower() in ADAPTER_TYPES else "mongodb",
            }
            storage = str(item.get("storage", "env")).strip().lower()
            if storage == "file":
                profile["storage"] = "file"
                profile["database"] = str(item.get("database", "")).strip()
                valid = CONNECTION_ID_PATTERN.fullmatch(profile["id"]) and profile["name"]
            else:
                profile["storage"] = "env"
                profile["uriEnv"] = str(item.get("uriEnv", "")).strip()
                profile["databaseEnv"] = str(item.get("databaseEnv", "")).strip()
                valid = (
                    CONNECTION_ID_PATTERN.fullmatch(profile["id"])
                    and profile["name"]
                    and ENV_KEY_PATTERN.fullmatch(profile["uriEnv"])
                    and ENV_KEY_PATTERN.fullmatch(profile["databaseEnv"])
                )
            if str(item.get("area") or "") in AREAS:
                profile["area"] = str(item["area"])
            if str(item.get("owner") or "").strip():          # who connected it: private to them unless shared
                profile["owner"] = str(item["owner"]).strip()[:64]
            if item.get("shared") is True:
                profile["shared"] = True
            folder = str(item.get("folder", "") or "").strip()
            if folder:
                try:
                    profile["folder"] = normalize_folder_path(folder)
                except ValueError:
                    LOG.warning("Data adapter %s has an invalid folder; it is shown at the top level", profile["id"])
            if valid:
                profiles.append(profile)
    # No data source is there by itself. Older installations that set MONGODB_URI / MONGODB_DATABASE keep their
    # "default" one until somebody deletes it.
    if not any(item["id"] == "default" for item in profiles) and _env_default():
        profiles.insert(0, {
            "id": "default",
            "name": "Default MongoDB",
            "storage": "env",
            "uriEnv": "MONGODB_URI",
            "databaseEnv": "MONGODB_DATABASE",
        })
    return profiles
