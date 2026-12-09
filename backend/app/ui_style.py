"""The page style of every page: Unikrew (the default: deep navy and warm amber), PixelFX (the first look), Studio (light and calm, one strong accent) or Bold
(heavy type, large rounded cards, bright flat colours). Day / night is a separate choice and works with each style.

  * the default for everyone: an admin sets it in Admin → Name & look (settings/ui-style.json in the system
    database, so every server behind a load balancer shows the same one); /api/branding hands it to every page,
    the sign-in page included;
  * each user's own choice: one row in user_settings (settingName "style"), so it follows them to any browser;
    the page also keeps it in localStorage, so it shows at once before the server answers.
"""
from __future__ import annotations

import threading
import time
from typing import Any

from backend.app.db import entities as ent, model

STYLES = ("unikrew", "pixelfx", "studio", "bold")
DEFAULT_STYLE = "unikrew"
KEY = "settings/ui-style.json"
SETTING = "style"
TTL_SECONDS = 30
_CACHE: dict[str, Any] = {"at": 0.0, "value": None}
_LOCK = threading.Lock()


def clean(value: Any) -> str:
    """One of STYLES, else ValueError."""
    style = str(value or "").strip().lower()
    if style not in STYLES:
        raise ValueError(f"Choose one of these styles: {', '.join(STYLES)}")
    return style


def default_style() -> str:
    """The style for users who did not choose one (and for the sign-in page); read again at most every 30 seconds."""
    with _LOCK:
        if _CACHE["value"] is not None and time.monotonic() - _CACHE["at"] < TTL_SECONDS:
            return str(_CACHE["value"])
    try:
        from backend.app.storage.store import get_store  # noqa: PLC0415
        saved = get_store().read_json(KEY) or {}
        style = clean(saved.get("default"))
    except Exception:  # noqa: BLE001 - a missing or broken setting must never stop a page from opening
        style = DEFAULT_STYLE
    with _LOCK:
        _CACHE.update(at=time.monotonic(), value=style)
    return style


def save_default(value: Any) -> str:
    style = clean(value)
    from backend.app.storage.store import get_store  # noqa: PLC0415
    get_store().write_json(KEY, {"default": style})
    with _LOCK:
        _CACHE.update(at=0.0, value=None)
    return style


def _user_id(username: str) -> str | None:
    from backend.app.db import people  # noqa: PLC0415
    row = people.find_user_row(username)
    return str(row["userId"]) if row else None


def user_style(username: str) -> str | None:
    """The user's own choice, or None (then the default applies)."""
    user_id = _user_id(username)
    if not user_id:
        return None
    row = ent.get_entities().get(ent.USER_SETTINGS, user_id, SETTING)
    value = (row or {}).get("value")
    return value if value in STYLES else None


def save_user_style(username: str, value: Any) -> str | None:
    """Keep the user's choice; "" or None goes back to the default. The value now in force for the user."""
    user_id = _user_id(username)
    if not user_id:
        raise LookupError("This account is not in the user list (a temporary setup account keeps its style in the browser)")
    db = ent.get_entities()
    if value in (None, ""):
        db.delete(ent.USER_SETTINGS, user_id, SETTING)
        return None
    style = clean(value)
    db.put(ent.USER_SETTINGS, {"userId": user_id, "settingName": SETTING, "value": style, "updatedAt": model.now()})
    return style
