"""API keys for client websites (/admin → API keys) and the link endpoint they call.

How a website runs a report:
  * server to server:  GET /generate/<ID>.pdf?Param=…   with header  X-API-Key: mrk_…
  * for a browser:     POST /api/v1/links  (X-API-Key)  → a signed /generate URL valid for a few minutes,
                       which the website puts in a link, a button or an <iframe>. The key never reaches the browser.
"""
from __future__ import annotations

import hashlib
import hmac
import os
import re
import time
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from typing import Any
from urllib.parse import quote, urlencode

from fastapi import FastAPI, HTTPException, Request

from backend.app import who
from backend.app.constants import OUTPUT_FORMATS, SIGNED_LINK_KEYS
from backend.app.db import get_records
from backend.app.definitions import clean_folder, validate_parameters
from backend.app.logs import LOG
from backend.app.security import api_keys, embed_tokens, webhooks
from backend.app.storage.files import normalize_folder_path

NAME_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 ._@-]{1,63}$")


def register(app: FastAPI, ctx: SimpleNamespace) -> None:
    """Add the API key endpoints to the app."""
    json_body = ctx.json_body
    require_admin = ctx.require_admin
    require_report_access = ctx.require_report_access
    report_in_scope = ctx.report_in_scope
    reports_by_id = ctx.reports_by_id

    def clean_folders(value: Any) -> list[str]:
        if value in (None, ""):
            return []
        if not isinstance(value, list):
            raise HTTPException(status_code=422, detail="folders must be a list of folder paths (empty = every folder)")
        try:
            return sorted({normalize_folder_path(str(item)) for item in value if str(item).strip("/ ")})
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None

    def clean_ips(value: Any) -> list[str]:
        import ipaddress  # noqa: PLC0415
        if value in (None, ""):
            return []
        items = [str(item).strip() for item in value if str(item).strip()] if isinstance(value, list) else None
        if items is None:
            raise HTTPException(status_code=422, detail="allowedIps must be a list such as [\"203.0.113.10\", \"10.0.0.0/8\"]")
        for item in items:
            try:
                ipaddress.ip_network(item, strict=False)
            except ValueError:
                raise HTTPException(status_code=422, detail=f"Not an IP address or range: {item}") from None
        return items

    def clean_expiry(value: Any) -> str | None:
        if value in (None, "", 0):
            return None
        try:
            days = int(value)
        except (TypeError, ValueError):
            raise HTTPException(status_code=422, detail="expiresInDays must be a whole number of days") from None
        if not 1 <= days <= 3650:
            raise HTTPException(status_code=422, detail="expiresInDays must be between 1 and 3650")
        return (datetime.now(timezone.utc) + timedelta(days=days)).isoformat(timespec="seconds")

    # ---------------------------------------------------------------- who manages which keys
    def manager(request: Request, mine: bool) -> dict[str, Any]:
        """{"admin": bool, "session": the signed-in user or None (admin token), "actor": name}. mine=True: the
        account's own keys (/api/account/api-keys, any signed-in user); else every key (Admin right)."""
        if mine:
            session = ctx.current_session(request)
            if session is None:
                raise HTTPException(status_code=401, detail="Sign in first")
            if request.method not in ("GET", "HEAD"):
                ctx.require_json_request(request)
            request.state.actor = session["username"]
            who.note(request.state.actor)
            return {"admin": False, "session": session, "actor": session["username"]}
        require_admin(request)
        return {"admin": True, "session": ctx.current_session(request), "actor": request.state.actor}

    def owned_key(who: dict[str, Any], key_id: str) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        keys = api_keys.load_keys()
        item = next((stored for stored in keys if stored["id"] == key_id), None)
        if item is None or (not who["admin"] and (item.get("owner") or "").casefold() != who["actor"].casefold()):
            raise HTTPException(status_code=404, detail="API key not found")
        return keys, item

    def owner_rights(username: str) -> set[str]:
        session = api_keys.owner_session({"owner": username})
        if session is None:
            raise HTTPException(status_code=422, detail=f"There is no active account named {username}")
        return session["rights"]

    def clean_scopes(value: Any, owner: str | None) -> list[str]:
        if not isinstance(value, list) or not value:
            raise HTTPException(status_code=422, detail=f"scopes: choose one or more of {', '.join(api_keys.SCOPES)}")
        scopes = sorted({str(item) for item in value})
        unknown = [item for item in scopes if item not in api_keys.SCOPES]
        if unknown:
            raise HTTPException(status_code=422, detail=f"Unknown scope {unknown[0]}; the scopes are {', '.join(api_keys.SCOPES)}")
        if owner:
            rights = owner_rights(owner)
            missing = [item for item in scopes if api_keys.SCOPE_RIGHTS[item] not in rights]
            if missing:
                need = api_keys.SCOPE_RIGHTS[missing[0]]
                raise HTTPException(status_code=422, detail=f"{owner} does not have the {need} right, which the scope \"{missing[0]}\" needs")
        return scopes

    def check_own_folders(who: dict[str, Any], folders: list[str]) -> None:
        """A user's own key: only folders the user may run reports in (an administrator may name any)."""
        if who["admin"] or who["session"] is None:
            return
        from backend.app.security import permissions  # noqa: PLC0415
        for folder in folders:
            if permissions.level(who["session"], folder) < permissions.RUN:
                raise HTTPException(status_code=422, detail=f"You may not run reports in /{folder}, so your key cannot either")

    def clean_count(value: Any, name: str, top: int) -> int | None:
        if value in (None, "", 0):
            return None
        if isinstance(value, int) and not isinstance(value, bool) and 1 <= value <= top:
            return value
        raise HTTPException(status_code=422, detail=f"{name} must be a whole number from 1 to {top:,} (empty = none)")

    def views(keys: list[dict[str, Any]]) -> list[dict[str, Any]]:
        # how much each key is used: calls in the last 30 days (from the API call log), to find keys nobody uses
        since = datetime.now(timezone.utc) - timedelta(days=30)
        records = get_records()
        out = []
        for item in keys:
            try:
                calls = len(records.api_calls(apiKeyId=item["id"], since=since, limit=10_000))
            except Exception:  # noqa: BLE001 - a missing log must not hide the keys
                calls = None
            out.append({**api_keys.key_view(item), "calls30": calls})
        return out

    def scope_choices(who: dict[str, Any]) -> list[dict[str, Any]]:
        rights = (who["session"] or {}).get("rights") if who["session"] else set(api_keys.SCOPE_RIGHTS.values())
        return [{"id": scope, "title": api_keys.SCOPE_TITLES[scope], "right": api_keys.SCOPE_RIGHTS[scope],
                 "allowed": who["admin"] or api_keys.SCOPE_RIGHTS[scope] in (rights or set())} for scope in api_keys.SCOPES]

    def list_keys(request: Request, mine: bool) -> dict[str, Any]:
        who = manager(request, mine)
        keys = api_keys.load_keys()
        if mine:
            keys = [item for item in keys if (item.get("owner") or "").casefold() == who["actor"].casefold()]
        return {"keys": views(keys), "unusedDays": 30, "scopes": scope_choices(who), "maxGraceHours": api_keys.MAX_GRACE_HOURS}

    async def create(request: Request, mine: bool) -> dict[str, Any]:
        who = manager(request, mine)
        payload = await json_body(request)
        name = str(payload.get("name", "")).strip()
        if not NAME_PATTERN.fullmatch(name):
            raise HTTPException(status_code=422, detail="Name: 2-64 letters, numbers, spaces, dot, @, _ or - (e.g. the client website)")
        if any(item.get("name", "").casefold() == name.casefold() for item in api_keys.load_keys()):
            raise HTTPException(status_code=409, detail="A key with this name already exists")
        owner = who["actor"] if mine else (str(payload.get("owner") or "").strip() or (who["session"] or {}).get("username"))
        if owner:
            owner_session = api_keys.owner_session({"owner": owner})
            if owner_session is None:
                raise HTTPException(status_code=422, detail=f"There is no active account named {owner}")
            owner = owner_session["username"]
            default = [scope for scope in api_keys.SCOPES if api_keys.SCOPE_RIGHTS[scope] in owner_session["rights"]]
        else:                                  # the admin token (automation) without an owner: a key of no user, as before owners
            default = list(api_keys.SCOPES)
        scopes = clean_scopes(payload.get("scopes", default), owner or None)
        folders = clean_folders(payload.get("folders"))
        check_own_folders(who, folders)
        if not who["admin"] and any(payload.get(name) not in (None, "") for name in ("ratePerMinute", "quotaPerDay")):
            raise HTTPException(status_code=403, detail="Only an administrator may set ratePerMinute or quotaPerDay")
        extra = {name: value for name, top in (("ratePerMinute", 100_000), ("quotaPerDay", 100_000_000))
                 if (value := clean_count(payload.get(name), name, top)) is not None}
        record, full_key = api_keys.create_key(name, folders, clean_ips(payload.get("allowedIps")), clean_expiry(payload.get("expiresInDays")),
                                               who["actor"], owner=owner, scopes=scopes, extra=extra)
        LOG.info("API key %s (%s) for %s created by %s", record["id"], name, owner, who["actor"])
        ctx.audit_event(request, "apikey.created", record["id"], {"name": name, "owner": owner, "scopes": scopes, "folders": record["folders"],
                                                                  "allowedIps": record["allowedIps"], "expiresAt": record["expiresAt"]})
        return {"key": api_keys.key_view(record), "secret": full_key,
                "note": "Copy this key now: it is shown only once. Keep it on the website's server, never in a browser."}

    async def update(request: Request, key_id: str, mine: bool) -> dict[str, Any]:
        who = manager(request, mine)
        payload = await json_body(request)
        keys, item = owned_key(who, key_id)
        only_admin = [name for name in ("owner", "ratePerMinute", "quotaPerDay") if name in payload]
        if only_admin and not who["admin"]:
            raise HTTPException(status_code=403, detail=f"Only an administrator may change {', '.join(only_admin)}")
        if "owner" in payload:
            owner = str(payload.get("owner") or "").strip()
            owner_rights(owner)
            item["owner"] = api_keys.owner_session({"owner": owner})["username"]
            if item.get("scopes"):
                clean_scopes(item["scopes"], item["owner"])        # the new owner must have the rights the key uses
        if "scopes" in payload:
            item["scopes"] = clean_scopes(payload["scopes"], item.get("owner") or None)
        if "disabled" in payload:
            item["disabled"] = bool(payload["disabled"])
        if "folders" in payload:
            item["folders"] = clean_folders(payload["folders"])
            check_own_folders(who, item["folders"])
        if "allowedIps" in payload:
            item["allowedIps"] = clean_ips(payload["allowedIps"])
        if "expiresInDays" in payload:
            item["expiresAt"] = clean_expiry(payload["expiresInDays"])
            item.pop("expiryNoticeAt", None)                      # a new date: a new reminder before it
        new_secret = None
        if "webhookUrl" in payload:
            url = str(payload.get("webhookUrl") or "").strip()
            if url:
                try:
                    item["webhookUrl"] = webhooks.check_url(url)
                except ValueError as exc:
                    raise HTTPException(status_code=422, detail=str(exc)) from None
                if not item.get("webhookSecret") or payload.get("rotateWebhookSecret") is True:
                    item["webhookSecret"] = new_secret = webhooks.new_secret()
            else:
                item.pop("webhookUrl", None)
                item.pop("webhookSecret", None)
        if "embedOrigins" in payload:
            try:
                origins = embed_tokens.clean_origins(payload.get("embedOrigins"))
            except ValueError as exc:
                raise HTTPException(status_code=422, detail=str(exc)) from None
            if origins:
                item["embedOrigins"] = origins
            else:
                item.pop("embedOrigins", None)
        for name, top in (("ratePerMinute", 100_000), ("quotaPerDay", 100_000_000)):
            if name in payload:
                value = clean_count(payload.get(name), name, top)
                if value is None:
                    item.pop(name, None)
                else:
                    item[name] = value
        api_keys.save_keys(keys)
        LOG.info("API key %s changed by %s", key_id, who["actor"])
        ctx.audit_event(request, "apikey.changed", key_id, {name: payload[name] for name in (
            "disabled", "folders", "allowedIps", "expiresInDays", "embedOrigins", "ratePerMinute", "quotaPerDay", "webhookUrl",
            "owner", "scopes") if name in payload})
        result: dict[str, Any] = {"key": api_keys.key_view(item)}
        if new_secret:
            result["webhookSecret"] = new_secret
            result["note"] = "Copy the webhook secret now: it is shown only once. The website uses it to check X-Reporting-Signature."
        return result

    async def rotate(request: Request, key_id: str, mine: bool) -> dict[str, Any]:
        who = manager(request, mine)
        payload = await json_body(request)
        owned_key(who, key_id)
        hours = clean_count(payload.get("graceHours", 24), "graceHours", api_keys.MAX_GRACE_HOURS) or 0
        item, full_key = api_keys.rotate_key(key_id, hours)
        LOG.info("API key %s rotated by %s (old secret for %s h)", key_id, who["actor"], hours)
        ctx.audit_event(request, "apikey.rotated", key_id, {"graceHours": hours})
        until = f"until {item['previousUntil']} (UTC)" if hours else "no longer"
        return {"key": api_keys.key_view(item), "secret": full_key,
                "note": f"Copy the new key now: it is shown only once. The old key works {until}; put the new one on the website before then."}

    def usage(request: Request, key_id: str, mine: bool) -> dict[str, Any]:
        """Calls per day for the key (last `days` days): all, errors (400 and up) and refused for limits (429), with the
        busiest addresses and endpoints."""
        who = manager(request, mine)
        _keys, item = owned_key(who, key_id)
        try:
            days = max(1, min(int(request.query_params.get("days", "30")), 90))
        except ValueError:
            days = 30
        today = datetime.now(timezone.utc).date()
        since = datetime.combine(today - timedelta(days=days - 1), datetime.min.time(), timezone.utc)
        rows = get_records().api_calls(apiKeyId=key_id, since=since, limit=50_000)
        per_day = {(today - timedelta(days=offset)).isoformat(): {"calls": 0, "errors": 0, "limited": 0} for offset in range(days)}
        addresses: dict[str, int] = {}
        endpoints: dict[str, int] = {}
        for row in rows:
            moment = row.get("calledAt")
            day = (moment.date().isoformat() if hasattr(moment, "date") else str(moment or "")[:10])
            bucket = per_day.get(day)
            if bucket is None:
                continue
            status = int(row.get("httpStatus") or 0)
            bucket["calls"] += 1
            bucket["errors"] += status >= 400 and status != 429
            bucket["limited"] += status == 429
            if row.get("clientIp"):
                addresses[row["clientIp"]] = addresses.get(row["clientIp"], 0) + 1
            endpoint = str(row.get("endpoint") or "?")
            endpoints[endpoint] = endpoints.get(endpoint, 0) + 1
        from backend.app.security import rate_store  # noqa: PLC0415
        top = lambda counts: [{"value": value, "calls": calls} for value, calls in sorted(counts.items(), key=lambda pair: -pair[1])[:5]]  # noqa: E731
        return {"key": api_keys.key_view(item), "days": [{"day": day, **counts} for day, counts in sorted(per_day.items())],
                "total": sum(bucket["calls"] for bucket in per_day.values()), "addresses": top(addresses), "endpoints": top(endpoints),
                "today": {"used": rate_store.day_used(key_id) if api_keys.quota_per_day(item) else None, "quota": api_keys.quota_per_day(item) or None},
                "truncated": len(rows) >= 50_000}

    def delete(request: Request, key_id: str, mine: bool) -> dict[str, Any]:
        who = manager(request, mine)
        keys, _item = owned_key(who, key_id)
        api_keys.save_keys([item for item in keys if item["id"] != key_id])
        LOG.info("API key %s deleted by %s", key_id, who["actor"])
        ctx.audit_event(request, "apikey.deleted", key_id)
        return {"status": "deleted", "id": key_id}

    # ---------------------------------------------------------------- every key (Admin) and one's own keys (any account)
    def routes(base: str, mine: bool) -> None:
        def _list(request: Request) -> dict[str, Any]:
            return list_keys(request, mine)

        async def _create(request: Request) -> dict[str, Any]:
            return await create(request, mine)

        async def _update(key_id: str, request: Request) -> dict[str, Any]:
            return await update(request, key_id, mine)

        async def _rotate(key_id: str, request: Request) -> dict[str, Any]:
            return await rotate(request, key_id, mine)

        def _usage(key_id: str, request: Request) -> dict[str, Any]:
            return usage(request, key_id, mine)

        def _delete(key_id: str, request: Request) -> dict[str, Any]:
            return delete(request, key_id, mine)

        app.add_api_route(base, _list, methods=["GET"])
        app.add_api_route(base, _create, methods=["POST"])
        app.add_api_route(base + "/{key_id}", _update, methods=["PUT"])
        app.add_api_route(base + "/{key_id}/rotate", _rotate, methods=["POST"])
        app.add_api_route(base + "/{key_id}/usage", _usage, methods=["GET"])
        app.add_api_route(base + "/{key_id}", _delete, methods=["DELETE"])

    routes("/api/admin/api-keys", mine=False)
    routes("/api/account/api-keys", mine=True)

    @app.post("/api/v1/links")
    async def create_signed_link(request: Request) -> dict[str, Any]:
        """For a client website's server: a short-lived URL that opens one report with fixed parameters.

        Body: {"report": "KFS_FAL", "format": "pdf", "parameters": {"Identifier": "123"}, "expiresInSeconds": 300}
        The parameters are part of the signature, so the person who opens the link cannot change them.
        """
        access = require_report_access(request, scope="links")
        scope = getattr(request.state, "report_scope", None)
        if scope is None or scope[0] != "key":
            raise HTTPException(status_code=403, detail="Signed links are issued to API keys: send the X-API-Key header")
        key = scope[1]
        payload = await json_body(request)
        report_id = str(payload.get("report", "")).strip()
        output_format = str(payload.get("format", "pdf")).strip().lower()
        folder = clean_folder(payload.get("folder"))         # when the same ID is published in several folders
        definition = reports_by_id.find(report_id, folder, lambda item: report_in_scope(request, item))
        if definition is None:
            raise ctx.unknown_report(request, report_id, folder)
        if output_format not in OUTPUT_FORMATS:
            raise HTTPException(status_code=422, detail="format must be pdf, xlsx or csv")
        parameters = payload.get("parameters") or {}
        if not isinstance(parameters, dict):
            raise HTTPException(status_code=422, detail="parameters must be an object such as {\"Identifier\": \"123\"}")
        if any(str(name) in SIGNED_LINK_KEYS for name in parameters):
            raise HTTPException(status_code=422, detail=f"{', '.join(SIGNED_LINK_KEYS)} are reserved and cannot be parameters")
        max_lifetime = int(os.getenv("REPORTING_SIGNED_LINK_MAX_SECONDS", "3600"))
        try:
            lifetime = int(payload.get("expiresInSeconds", 300))
        except (TypeError, ValueError):
            raise HTTPException(status_code=422, detail="expiresInSeconds must be a number") from None
        lifetime = max(30, min(lifetime, max_lifetime))
        pairs = []
        for name, value in parameters.items():
            values = value if isinstance(value, list) else [value]
            pairs.extend((str(name), "" if item is None else str(item)) for item in values)
        try:
            validate_parameters(definition, pairs)          # tell the website now, not when someone opens the link
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None
        expires = int(time.time()) + lifetime
        pairs = [pair for pair in pairs if pair[0] != "Folder"] + [("Folder", definition.folder), ("KeyId", key["id"]), ("Expires", str(expires))]
        path = f"/generate/{quote(report_id)}.{output_format}"
        query = urlencode(pairs, quote_via=quote)
        signature = hmac.new(api_keys.link_secret().encode("utf-8"), f"{path}?{query}".encode("utf-8"), hashlib.sha256).hexdigest()
        url = f"{path}?{query}&Signature={signature}"
        LOG.info("Signed link for %s issued to %s (%s s)", report_id, access, lifetime)
        return {"url": url, "expiresAt": datetime.fromtimestamp(expires, timezone.utc).isoformat(timespec="seconds")}
