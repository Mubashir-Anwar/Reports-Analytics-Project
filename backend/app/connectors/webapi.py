"""Web API (JSON) data source: another system's REST API read into tables, so reports, Query and Analytics use it with
the same read-only SQL as a database.

The connection is kept (encrypted with the other passwords) as  webapi://<host>/api?c=<base64url of JSON>:

    {"base": "https://api.example.com/v1",
     "auth": {"kind": "none" | "bearer" | "header" | "basic", "name": "X-API-Key", "user": "", "value": "…"},
     "tables": [{"name": "orders", "path": "/orders?status=open", "rows": "data.items"}]}

* Only GET is sent, to addresses under `base`; the credential never goes to another host and redirects are not followed.
* Internal addresses are refused (REPORTING_API_SOURCE_ALLOW_PRIVATE=true allows sites on the own network);
  the cloud metadata service always is.
* `rows` says where the list of records is; empty = found by itself (the answer, or data / items / results / rows…).
* More pages: a "next" link (in the JSON or the Link header) on the same host is followed, at most MAX_PAGES.
* The answer is kept for FRESH_SECONDS, so a busy report does not hammer the other API. The copy is kept under a hash
  of the whole connection, credential included: nobody else's data source can read it. An API that cannot be reached is
  an error, never silently old data.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import threading
import time
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, quote, urljoin, urlsplit
from urllib.request import Request

from backend.app.connectors.errors import ConnectorQueryError

FRESH_SECONDS = 60
MAX_TABLES = 10
MAX_PAGES = 50
MAX_ROWS = 100_000
MAX_BYTES = 25 * 1024 * 1024
TIMEOUT_SECONDS = 20
TOTAL_SECONDS = 60
LIST_NAMES = ("data", "items", "results", "rows", "records", "value", "values", "list", "content")
HEADER_NAME = re.compile(r"^[A-Za-z][A-Za-z0-9-]{0,60}$")
_LOCKS: dict[str, Any] = {}
_LOCKS_GUARD = threading.Lock()
_SWEPT = float("-inf")


def encode(config: dict[str, Any]) -> str:
    """The URL that keeps this connection (the wizard makes the same one)."""
    body = base64.urlsafe_b64encode(json.dumps(config).encode()).decode().rstrip("=")
    return f"webapi://{urlsplit(config['base']).hostname}/api?c={body}"


def decode(url: str) -> dict[str, Any]:
    """The checked connection of a webapi:// URL; ConnectorQueryError says what is wrong with it."""
    raw = (parse_qs(urlsplit(url).query).get("c") or [""])[0]
    try:
        config = json.loads(base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4)))
    except ValueError:
        raise ConnectorQueryError("The Web API connection cannot be read; enter it again") from None
    if not isinstance(config, dict):
        raise ConnectorQueryError("The Web API connection cannot be read; enter it again")
    base = str(config.get("base") or "").strip()
    parts = urlsplit(base)
    if parts.scheme not in ("https", "http") or not parts.hostname:
        raise ConnectorQueryError("The address of the API starts with https:// (or http://)")
    if parts.username or parts.password:
        raise ConnectorQueryError("Put the user name and password in the sign-in fields, not in the address")
    auth = config.get("auth") if isinstance(config.get("auth"), dict) else {}
    kind = str(auth.get("kind") or "none")
    if kind not in ("none", "bearer", "header", "basic"):
        raise ConnectorQueryError("The sign-in of the API must be none, bearer, header or basic")
    if kind == "header" and not HEADER_NAME.fullmatch(str(auth.get("name") or "")):
        raise ConnectorQueryError("Give the name of the header, such as X-API-Key")
    if any(c in str(auth.get(k) or "") for k in ("value", "user") for c in "\r\n"):
        raise ConnectorQueryError("The key may not have line breaks")
    tables = config.get("tables")
    if not isinstance(tables, list) or not 1 <= len(tables) <= MAX_TABLES:
        raise ConnectorQueryError(f"Give 1 to {MAX_TABLES} tables (addresses) of the API")
    clean, taken = [], set()
    from backend.app.connectors.sources import _plain_name
    for item in tables:
        if not isinstance(item, dict):
            raise ConnectorQueryError("Every table needs a name and an address")
        path = str(item.get("path") or "").strip()
        address = join(base, path)
        if _site(address) != _site(base):
            raise ConnectorQueryError(f"{path} is on another host than the API")
        clean.append({"name": _plain_name(str(item.get("name") or path.split("?")[0].rstrip("/").rsplit("/", 1)[-1]), taken),
                      "url": address, "rows": str(item.get("rows") or "").strip()[:200]})
    return {"base": base, "host": _site(base), "tables": clean,
            "auth": {"kind": kind, "name": str(auth.get("name") or ""), "user": str(auth.get("user") or ""), "value": str(auth.get("value") or "")}}


def _site(address: str) -> tuple[str, str | None, int | None]:
    parts = urlsplit(address)
    try:
        return parts.scheme, parts.hostname, parts.port or (443 if parts.scheme == "https" else 80)
    except ValueError:
        raise ConnectorQueryError("The port in the address is not a number") from None


def join(base: str, path: str) -> str:
    """The address of one table: under the base address; a whole https:// address is taken as it is."""
    if re.match(r"^[a-z][a-z0-9+.-]*:", path, re.IGNORECASE) or path.startswith("//"):
        return urljoin(base, path)
    if not path:
        return base
    return f"{base.rstrip('/')}/{path.lstrip('/')}" if not path.startswith("?") else f"{base}{path}"


def source_id(url: str) -> str:
    return f"webapi-{hashlib.sha256(url.encode()).hexdigest()[:40]}"


def _headers(auth: dict[str, str]) -> dict[str, str]:
    out = {"Accept": "application/json", "User-Agent": "reporting-service"}
    if auth["kind"] == "bearer":
        out["Authorization"] = f"Bearer {auth['value']}"
    elif auth["kind"] == "header":
        out[auth["name"]] = auth["value"]
    elif auth["kind"] == "basic":
        out["Authorization"] = "Basic " + base64.b64encode(f"{auth['user']}:{auth['value']}".encode()).decode()
    return out


def _check(address: str) -> None:
    from backend.app.security import outbound
    parts = urlsplit(address)
    try:
        outbound.refuse_metadata(parts.hostname, outbound._port(parts))
        if os.getenv("REPORTING_API_SOURCE_ALLOW_PRIVATE", "").strip().lower() != "true" and not outbound.private_allowed():
            outbound.check_url(f"{parts.scheme}://{parts.netloc}/")
    except ValueError as exc:
        text = str(exc).replace("The webhook host", "The API host").replace("REPORTING_WEBHOOK_ALLOW_PRIVATE", "REPORTING_API_SOURCE_ALLOW_PRIVATE")
        raise ConnectorQueryError(text) from None


def _get(address: str, headers: dict[str, str]) -> tuple[Any, str]:
    """(the JSON, the Link header) of one GET."""
    from backend.app.security import outbound
    _check(address)
    host = urlsplit(address).hostname
    try:
        with outbound.open_url(Request(quote(address, safe=":/?&=%#+,;@!$'()*[]~"), headers=headers), TIMEOUT_SECONDS) as response:
            data = response.read(MAX_BYTES + 1)
            link = response.headers.get("Link", "") or ""
    except HTTPError as exc:
        reason = {401: "it wants a sign-in (401): check the key", 403: "the key may not read this (403)", 404: "there is nothing at this address (404)",
                  429: "too many calls (429): try again later"}.get(exc.code, f"HTTP {exc.code}")
        if 300 <= exc.code < 400:
            reason = f"it answers with a redirect ({exc.code}); give the final address"
        raise ConnectorQueryError(f"The API at {host} refused {urlsplit(address).path}: {reason}") from None
    except (URLError, TimeoutError, OSError, ValueError) as exc:
        raise ConnectorQueryError(f"The API at {host} cannot be reached: {str(getattr(exc, 'reason', exc))[:160]}") from None
    if len(data) > MAX_BYTES:
        raise ConnectorQueryError(f"The answer of {host} is larger than {MAX_BYTES // 1024 // 1024} MB: ask for fewer records in the address")
    try:
        return json.loads(data.decode("utf-8-sig")), link
    except ValueError:
        raise ConnectorQueryError(f"{host} did not answer with JSON at {urlsplit(address).path}") from None


def _dig(value: Any, path: str) -> Any:
    for part in [p for p in re.split(r"[./]", path) if p and p != "$"]:
        if isinstance(value, dict):
            value = value.get(part)
        elif isinstance(value, list) and part.isdigit() and int(part) < len(value):
            value = value[int(part)]
        else:
            return None
    return value


def find_rows(answer: Any, path: str = "") -> list[Any]:
    """The list of records in an answer."""
    if path:
        found = _dig(answer, path)
        if found is None:
            raise ConnectorQueryError(f"The answer has no “{path}”")
        return found if isinstance(found, list) else [found]
    if isinstance(answer, list):
        return answer
    if isinstance(answer, dict):
        for name in LIST_NAMES:
            found = answer.get(name)
            if isinstance(found, list):
                return found
            if isinstance(found, dict):
                inner = [v for v in found.values() if isinstance(v, list)]
                if len(inner) == 1:
                    return inner[0]
        lists = [v for v in answer.values() if isinstance(v, list) and v and isinstance(v[0], dict)]
        return lists[0] if len(lists) == 1 else [answer]
    return [answer]


def next_page(answer: Any, link: str, address: str) -> str:
    """The address of the next page, or ''."""
    found = re.search(r'<([^>]+)>\s*;[^,]*rel="?next"?', link)
    if found:
        return urljoin(address, found.group(1))
    if isinstance(answer, dict):
        for path in ("next", "links.next", "_links.next.href", "links.next.href", "paging.next", "pagination.next", "@odata.nextLink"):
            value = answer.get(path) if path.startswith("@") else _dig(answer, path)
            if isinstance(value, str) and re.match(r"^(https?://|/|\?)", value):
                return urljoin(address, value)
    return ""


def _flat(record: Any) -> dict[str, Any]:
    if not isinstance(record, dict):
        return {"value": record}
    out: dict[str, Any] = {}
    for key, value in record.items():
        if isinstance(value, dict):
            for inner, item in value.items():
                out[f"{key}_{inner}"] = json.dumps(item, ensure_ascii=False) if isinstance(item, (dict, list)) else item
        else:
            out[str(key)] = json.dumps(value, ensure_ascii=False) if isinstance(value, list) else value
    return out


def read_table(config: dict[str, Any], table: dict[str, str], stop_at: float) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    address, seen, headers = table["url"], set(), _headers(config["auth"])
    for _page in range(MAX_PAGES):
        seen.add(address)
        answer, link = _get(address, headers)
        rows.extend(_flat(item) for item in find_rows(answer, table["rows"]))
        if len(rows) > MAX_ROWS:
            raise ConnectorQueryError(f"{table['name']}: more than {MAX_ROWS:,} records; ask for fewer in the address")
        address = next_page(answer, link, address)
        if not address or address in seen or _site(address) != config["host"]:
            return rows
        if time.monotonic() > stop_at:
            raise ConnectorQueryError(f"{table['name']}: the API needs longer than {TOTAL_SECONDS} s for all its pages")
    raise ConnectorQueryError(f"{table['name']}: more than {MAX_PAGES} pages; ask for bigger pages or fewer records in the address")


def lock_of(url: str) -> Any:
    """One at a time per connection: reading the API again and copying its tables."""
    with _LOCKS_GUARD:
        return _LOCKS.setdefault(source_id(url), threading.RLock())


def refresh(url: str, *, force: bool = False) -> dict[str, Any]:
    """The tables of this API, read again when the copy is older than FRESH_SECONDS."""
    import duckdb

    from backend.app.connectors import sources
    config, key = decode(url), source_id(url)
    with lock_of(url):                           # ten reports at the same moment ask the other API once
        current = sources.manifest(key)
        if not force and current.get("tables") and current.get("checked", 0) > time.time() - FRESH_SECONDS:
            return current
        stop_at, tables = time.monotonic() + TOTAL_SECONDS, []
        con = duckdb.connect()
        try:
            for table in config["tables"]:
                rows = read_table(config, table, stop_at)
                header = list(dict.fromkeys(name for row in rows for name in row))
                if not header:                   # nothing today: the columns of the copy before
                    header = next((t["columns"] for t in current.get("tables", []) if t["name"] == table["name"]), [])
                if not header:
                    raise ConnectorQueryError(f"{table['name']}: the API sent no records, so its columns are not known yet")
                tables.append({"name": table["name"], "file": "Web API", "sheet": table["name"],
                               "data": sources._rows_to_parquet(con, header, [[row.get(name) for name in header] for row in rows])})
        finally:
            con.close()
        _sweep(sources, keep=key)
        return sources._write_tables(key, tables, {"checked": time.time()})


def _sweep(sources: Any, keep: str) -> None:
    """Copies nobody read for a day (a connection tried in the wizard, or changed since) are deleted; once an hour."""
    global _SWEPT
    if time.monotonic() - _SWEPT < 3600:
        return
    _SWEPT = time.monotonic()
    for name in {key.split("/")[1] for key in sources.store().keys("sources") if key.startswith("sources/webapi-") and key.count("/") > 1}:
        if name != keep and sources.manifest(name).get("checked", 0) < time.time() - 86_400:
            sources.remove_source(name)


def forget(url: str) -> None:
    """The data source was deleted: its copy too."""
    from backend.app.connectors import sources
    sources.remove_source(source_id(url))
