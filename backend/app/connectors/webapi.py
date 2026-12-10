"""Web API (JSON) data source: another system's REST API read into tables, so reports, Query and Analytics use it with
the same read-only SQL as a database.

The connection is kept (encrypted with the other passwords) as  webapi://<host>/api?c=<base64url of JSON>:

    {"base": "https://api.example.com/v1",
     "auth": {"kind": "none" | "bearer" | "header" | "basic", "name": "X-API-Key", "user": "", "value": "…"},
     "tables": [{"name": "orders", "path": "/orders?status=open", "rows": "data.items"}]}

* Only GET is sent, to addresses under `base`; the credential never goes to another host and redirects are not followed.
* A credential is only sent over https. REPORTING_API_SOURCE_ALLOW_HTTP_AUTH=true allows plain http for a trusted
  network; an API without a sign-in may use http.
* Internal addresses are refused (REPORTING_API_SOURCE_ALLOW_PRIVATE=true allows sites on the own network; the webhook
  setting does not count here); the cloud metadata service always is. The check is made at the connection itself, for
  every page (security/outbound.py).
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
from http.client import HTTPException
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
# headers that steer the call itself, not a sign-in
NOT_HEADERS = {"host", "connection", "content-length", "transfer-encoding", "te", "trailer", "upgrade", "expect", "keep-alive"}
_LOCKS = [threading.RLock() for _ in range(128)]       # a connection always gets the same one; the list never grows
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
    try:
        parts = urlsplit(base)
    except ValueError:
        raise ConnectorQueryError("The address of the API is not valid") from None
    if parts.scheme not in ("https", "http") or not parts.hostname or re.search(r"[\s\x00-\x1f]", base):
        raise ConnectorQueryError("The address of the API starts with https:// (or http://)")
    if parts.username or parts.password:
        raise ConnectorQueryError("Put the user name and password in the sign-in fields, not in the address")
    auth = config.get("auth") if isinstance(config.get("auth"), dict) else {}
    kind = str(auth.get("kind") or "none")
    if kind not in ("none", "bearer", "header", "basic"):
        raise ConnectorQueryError("The sign-in of the API must be none, bearer, header or basic")
    if kind == "header" and not HEADER_NAME.fullmatch(str(auth.get("name") or "")):
        raise ConnectorQueryError("Give the name of the header, such as X-API-Key")
    if kind == "header" and str(auth.get("name")).lower() in NOT_HEADERS:
        raise ConnectorQueryError(f"{auth.get('name')} cannot be the header of the key")
    if kind != "none" and parts.scheme != "https" and not http_auth_allowed():
        raise ConnectorQueryError("This API has a sign-in, so its address must start with https://: over http anyone on the way can "
                                  "read the key. (Only for a trusted network: REPORTING_API_SOURCE_ALLOW_HTTP_AUTH=true)")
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
        try:
            address = join(base, path)
        except ValueError:
            raise ConnectorQueryError(f"{path} is not an address") from None
        if _site(address) != _site(base):
            raise ConnectorQueryError(f"{path} is on another host than the API")
        clean.append({"name": _plain_name(str(item.get("name") or path.split("?")[0].rstrip("/").rsplit("/", 1)[-1]), taken),
                      "url": address, "rows": str(item.get("rows") or "").strip()[:200]})
    return {"base": base, "host": _site(base), "tables": clean,
            "auth": {"kind": kind, "name": str(auth.get("name") or ""), "user": str(auth.get("user") or ""), "value": str(auth.get("value") or "")}}


def http_auth_allowed() -> bool:
    return os.getenv("REPORTING_API_SOURCE_ALLOW_HTTP_AUTH", "").strip().lower() == "true"


def private_allowed() -> bool:
    return os.getenv("REPORTING_API_SOURCE_ALLOW_PRIVATE", "").strip().lower() == "true"


def _site(address: str) -> tuple[str, str | None, int | None]:
    try:
        parts = urlsplit(address)
        return parts.scheme, parts.hostname, parts.port or (443 if parts.scheme == "https" else 80)
    except ValueError:
        raise ConnectorQueryError("The address (or its port) is not valid") from None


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
    """The address rules with their reasons, before the call; the connection itself checks again what it connects to."""
    from backend.app.security import outbound
    _scheme, host, port = _site(address)
    try:
        if private_allowed():
            outbound.refuse_metadata(host, port)
        else:
            outbound.check_host(host, port, allow_private=False, what="The API host", setting="REPORTING_API_SOURCE_ALLOW_PRIVATE")
    except ValueError as exc:
        raise ConnectorQueryError(str(exc)) from None


def _read(response: Any, stop_at: float) -> bytes:
    """The body, at most MAX_BYTES + 1 of it. A server that sends a little at a time is cut off at stop_at."""
    parts, size = [], 0
    while size <= MAX_BYTES:
        if time.monotonic() > stop_at:
            raise TimeoutError(f"the answer takes longer than {TOTAL_SECONDS} s")
        piece = response.read1(min(262_144, MAX_BYTES + 1 - size))
        if not piece:
            break
        parts.append(piece)
        size += len(piece)
    return b"".join(parts)


def _get(address: str, headers: dict[str, str], stop_at: float) -> tuple[Any, str]:
    """(the JSON, the Link header) of one GET."""
    from backend.app.security import outbound
    _check(address)
    host = urlsplit(address).hostname
    try:
        with outbound.open_url(Request(quote(address, safe=":/?&=%#+,;@!$'()*[]~"), headers=headers), TIMEOUT_SECONDS,
                               allow_private=private_allowed()) as response:
            data = _read(response, stop_at)
            link = response.headers.get("Link", "") or ""
    except HTTPError as exc:
        reason = {401: "it wants a sign-in (401): check the key", 403: "the key may not read this (403)", 404: "there is nothing at this address (404)",
                  429: "too many calls (429): try again later"}.get(exc.code, f"HTTP {exc.code}")
        if 300 <= exc.code < 400:
            reason = f"it answers with a redirect ({exc.code}); give the final address"
        raise ConnectorQueryError(f"The API at {host} refused {urlsplit(address).path}: {reason}") from None
    except (URLError, TimeoutError, OSError, ValueError, HTTPException) as exc:
        raise ConnectorQueryError(f"The API at {host} cannot be reached: {str(getattr(exc, 'reason', exc))[:160]}") from None
    if len(data) > MAX_BYTES:
        raise ConnectorQueryError(f"The answer of {host} is larger than {MAX_BYTES // 1024 // 1024} MB: ask for fewer records in the address")
    try:
        return json.loads(data.decode("utf-8-sig")), link
    except (ValueError, RecursionError):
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
        answer, link = _get(address, headers, stop_at)
        rows.extend(_flat(item) for item in find_rows(answer, table["rows"]))
        if len(rows) > MAX_ROWS:
            raise ConnectorQueryError(f"{table['name']}: more than {MAX_ROWS:,} records; ask for fewer in the address")
        try:
            address = next_page(answer, link, address)
        except ValueError:                       # the API gave something that is not an address
            return rows
        if not address or address in seen or _site(address) != config["host"]:
            return rows
        if time.monotonic() > stop_at:
            raise ConnectorQueryError(f"{table['name']}: the API needs longer than {TOTAL_SECONDS} s for all its pages")
    raise ConnectorQueryError(f"{table['name']}: more than {MAX_PAGES} pages; ask for bigger pages or fewer records in the address")


def lock_of(url: str) -> Any:
    """One at a time per connection: reading the API again and copying its tables."""
    return _LOCKS[int(hashlib.sha256(url.encode()).hexdigest()[:8], 16) % len(_LOCKS)]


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
