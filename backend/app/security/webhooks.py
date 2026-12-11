"""Signed webhook calls: the one way the service tells another system that something happened.

Used by API keys (job.finished), automations (report.run.failed, …) and flows (flow.step). A call is

    POST <url>
    Content-Type: application/json
    X-Reporting-Event: job.finished
    X-Reporting-Delivery: dlv_…            (when the sender gives one; the same on a retry)
    X-Reporting-Timestamp: 1794895000
    X-Reporting-Signature: sha256=<hex HMAC-SHA256(secret, "<timestamp>.<body>")>

    {"event": "job.finished", …}

The receiver checks the signature (and that the timestamp is recent). The URL rules (http/https, no internal or cloud
metadata address, no redirects, checked again at every call) are in security/outbound.py; each call has a 5-second
time-out.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import secrets
import time
import urllib.error
import urllib.request
from typing import Any
from urllib.parse import urlparse

from backend.app.logs import LOG
from backend.app.security import outbound
from backend.app.security.outbound import check_url

__all__ = ["check_url", "deliver", "deliver_later", "new_secret", "shown_url", "signature", "urlparse"]

TIMEOUT_SECONDS = 5
RETRY_SECONDS = 10


def shown_url(url: str) -> str:
    """The address as people may see it again: the rest of a webhook's address is often its password (whoever knows it
    can send), so only the host is shown, with six letters that tell two addresses apart."""
    parsed = urlparse(str(url or ""))
    if parsed.path in ("", "/") and not parsed.query and not parsed.fragment:
        return url
    host = parsed.netloc.rpartition("@")[2]
    return f"{parsed.scheme}://{host}/…{hashlib.sha256(url.encode('utf-8')).hexdigest()[:6]}"


def new_secret() -> str:
    return "whsec_" + secrets.token_urlsafe(32)


def signature(secret: str, timestamp: str, body: bytes) -> str:
    return "sha256=" + hmac.new(secret.encode("utf-8"), timestamp.encode("ascii") + b"." + body, hashlib.sha256).hexdigest()


def deliver(url: str, secret: str, event: str, payload: dict[str, Any], *, delivery_id: str = "") -> tuple[bool, str]:
    """POST the event now. (ok, short result) — never raises. delivery_id: sent as X-Reporting-Delivery."""
    try:
        target = check_url(url)
    except ValueError as exc:
        return False, str(exc)
    body = json.dumps({"event": event, **payload}, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    stamp = str(int(time.time()))
    request = urllib.request.Request(target, data=body, method="POST", headers={
        "Content-Type": "application/json", "User-Agent": "mongo-reporting-webhook/1", "X-Reporting-Event": event,
        "X-Reporting-Timestamp": stamp, "X-Reporting-Signature": signature(secret, stamp, body),
        **({"X-Reporting-Delivery": delivery_id} if delivery_id else {})})
    try:
        with outbound.open_url(request, TIMEOUT_SECONDS, allow_private=outbound.private_allowed()) as answer:
            return 200 <= answer.status < 300, f"HTTP {answer.status}"
    except ValueError as exc:
        return False, str(exc)
    except urllib.error.HTTPError as exc:
        return False, f"HTTP {exc.code}"
    except (urllib.error.URLError, OSError) as exc:
        return False, type(exc).__name__


def deliver_later(url: str, secret: str, event: str, payload: dict[str, Any], on_done: Any = None) -> None:
    """Send in the background (one retry after 10 s); on_done(ok, result) is called at the end."""
    from backend.app import background  # noqa: PLC0415

    def work() -> None:
        ok, result = deliver(url, secret, event, payload)
        if not ok:
            time.sleep(RETRY_SECONDS)
            ok, result = deliver(url, secret, event, payload)
        if not ok:
            LOG.warning("Webhook %s to %s failed: %s", event, urlparse(url).hostname, result)
        if on_done:
            on_done(ok, result)
    background.submit("webhooks", work)
