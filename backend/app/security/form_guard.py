"""Guards for the forms anyone may send without signing in ("Request an account", "Forgot password").

* a form token: signed (HMAC), made when the page opens the form, for one purpose, good for one send, at least a few
  seconds old (a person needs time to fill the form; a script posts at once) and at most TOKEN_HOURS old;
* a hidden field ("website") people never see: only a bot fills it;
* small helpers for limits kept in the shared state, so they hold across instances.

Every refusal that is not about a field says only "reload the form" or "too quick", so a bot learns nothing else.
"""
from __future__ import annotations

import hashlib
import hmac
import os
import secrets
import time
from typing import Any

from fastapi import HTTPException

from backend.app.security import shared_state

TOKEN_HOURS = 2
HIDDEN_FIELD = "website"
OUT_OF_DATE = "This form is out of date: reload the page and fill it in again"
SENT_ALREADY = "This form was sent already: reload the page to send another request"
TOO_QUICK = "That was very quick. Check the form and send it again"


def _secret(purpose: str) -> bytes:
    base = os.getenv("REPORTING_ADMIN_TOKEN", "").encode("utf-8") + os.getenv("REPORTING_SESSION_SECRET", "").encode("utf-8")
    return hmac.new(base, f"public-form-v1:{purpose}".encode("utf-8"), hashlib.sha256).digest()


def setting(name: str, default: int, low: int, high: int) -> int:
    """An integer setting from the environment, kept between low and high."""
    try:
        return max(low, min(int(os.getenv(name, str(default))), high))
    except ValueError:
        return default


def make_token(purpose: str) -> str:
    body = f"{int(time.time())}.{secrets.token_hex(8)}"
    return body + "." + hmac.new(_secret(purpose), body.encode("ascii"), hashlib.sha256).hexdigest()[:32]


def check_token(token: Any, purpose: str, min_seconds: int) -> str:
    """The token's used-once key, or an HTTPException (400 out of date or sent already, 429 too quick)."""
    parts = str(token or "").split(".")
    if len(parts) != 3 or not parts[0].isdigit():
        raise HTTPException(status_code=400, detail=OUT_OF_DATE)
    body = f"{parts[0]}.{parts[1]}"
    expected = hmac.new(_secret(purpose), body.encode("ascii", "ignore"), hashlib.sha256).hexdigest()[:32]
    age = time.time() - int(parts[0])
    if not secrets.compare_digest(parts[2], expected) or age > TOKEN_HOURS * 3600 or age < -60:
        raise HTTPException(status_code=400, detail=OUT_OF_DATE)
    used = f"form:{purpose}:{parts[1][:32]}"
    if shared_state.claimed_at(used) is not None:            # the early answer; use_up() is what decides
        raise HTTPException(status_code=400, detail=SENT_ALREADY)
    if age < min_seconds:
        raise HTTPException(status_code=429, detail=TOO_QUICK)
    return used


def use_up(used: str) -> None:
    """Take the token: HTTPException 400 when it was sent already, also by a request at this very moment on another
    instance. Call it once the form passed its field checks, and before anything is stored, counted or e-mailed."""
    if not shared_state.claim_once(used, TOKEN_HOURS * 3600 + 120):
        raise HTTPException(status_code=400, detail=SENT_ALREADY)


def is_bot(payload: dict[str, Any]) -> bool:
    """The hidden field was filled: only a bot does that."""
    return bool(str(payload.get(HIDDEN_FIELD) or "").strip())


def count(*keys: tuple[str, float]) -> None:
    """Count one event under each (key, window seconds)."""
    for key, window in keys:
        shared_state.record_failure(key, window)


def over(key: str, window: float, limit: int) -> bool:
    return shared_state.recent_failures(key, window) >= limit


def once_per(key: str, window: float) -> bool:
    """True the first time in each window (then counted), False until the window has passed."""
    if shared_state.recent_failures(key, window) or not shared_state.claim_once(f"{key}:{int(time.time() // window)}", window * 2):
        return False
    shared_state.record_failure(key, window)
    return True
