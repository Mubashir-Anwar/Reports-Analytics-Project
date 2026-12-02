"""Every HTTP call the server makes to an address a person typed goes through here.

    check_url(url)            a webhook / delivery / automation / flow URL: http(s), no user:password, ≤ 500 characters,
                              not internal (unless REPORTING_WEBHOOK_ALLOW_PRIVATE=true), never cloud metadata
    open_url(request, t)      the call: cloud metadata refused, redirects not followed, a time-out always
    refuse_metadata_url(url)  only the metadata rule (data sources on the own network are fine)

Cloud metadata: on AWS, Azure, Google Cloud, Oracle and most other clouds, http://169.254.169.254 (and fd00:ec2::254)
hands out the machine's own credentials to whoever asks from inside it. A URL that points there (directly, by a host
name that resolves there, or by a redirect) would let a user read them. Databases and tools on the own network stay
allowed: they are never on a link-local address.

The address is checked just before each call (a DNS answer may change).
"""
from __future__ import annotations

import ipaddress
import os
import socket
import urllib.request
from typing import Any
from urllib.parse import urlparse

METADATA_HOSTS = {"metadata", "metadata.google.internal", "metadata.goog", "instance-data", "instance-data.ec2.internal"}
MAX_URL = 500


def is_metadata(address: str) -> bool:
    try:
        ip = ipaddress.ip_address(str(address).split("%", 1)[0])
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    return ip.is_link_local or ip == ipaddress.ip_address("fd00:ec2::254")


def _addresses(host: str, port: int | None) -> set[str] | None:
    try:
        return {info[4][0] for info in socket.getaddrinfo(host, port or 80)}
    except OSError:
        return None


def refuse_metadata(host: str | None, port: int | None = None) -> None:
    """ValueError when the host is (or resolves to) a cloud metadata / link-local address."""
    name = str(host or "").strip().strip("[]").rstrip(".").lower()
    if not name:
        return
    if name in METADATA_HOSTS:
        raise ValueError(f"{name} is the cloud metadata service; the server does not call it")
    for address in _addresses(name, port) or ():   # cannot be resolved: the call itself fails later
        if is_metadata(address):
            raise ValueError(f"{name} is a link-local address ({address}), such as the cloud metadata service; "
                             "the server does not call it")


def _port(parsed: Any) -> int | None:
    try:
        return parsed.port
    except ValueError:
        return None


def refuse_metadata_url(url: str) -> None:
    parsed = urlparse(str(url or ""))
    refuse_metadata(parsed.hostname, _port(parsed))


def private_allowed() -> bool:
    return os.getenv("REPORTING_WEBHOOK_ALLOW_PRIVATE", "").strip().lower() == "true"


def check_url(url: str) -> str:
    """A URL the server may call for a webhook, an automation, a flow or a delivery; else ValueError with the reason."""
    parsed = urlparse(str(url or "").strip())
    if parsed.scheme not in ("https", "http") or not parsed.hostname:
        raise ValueError("The webhook URL must start with https:// (or http://) and name a host")
    if parsed.username or parsed.password:
        raise ValueError("Put no user name or password in the webhook URL; the call is signed instead")
    if len(url) > MAX_URL:
        raise ValueError("The webhook URL is too long")
    refuse_metadata(parsed.hostname, _port(parsed))   # never, even with REPORTING_WEBHOOK_ALLOW_PRIVATE=true
    if not private_allowed():
        port = _port(parsed) or (443 if parsed.scheme == "https" else 80)
        addresses = _addresses(parsed.hostname, port)
        if addresses is None:
            raise ValueError(f"The webhook host {parsed.hostname} cannot be found")
        for address in addresses:
            ip = ipaddress.ip_address(address.split("%", 1)[0])
            if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast or ip.is_unspecified:
                raise ValueError(f"The webhook host {parsed.hostname} is an internal address ({ip}); "
                                 "set REPORTING_WEBHOOK_ALLOW_PRIVATE=true to allow sites on your own network")
    return str(url).strip()


class NoRedirect(urllib.request.HTTPRedirectHandler):
    """A redirect is an answer, not an instruction: the call never goes on to another address."""
    def redirect_request(self, *_args: Any, **_kwargs: Any) -> None:
        return None


def open_url(request: urllib.request.Request, timeout: float) -> Any:
    """urlopen for an address a person typed: cloud metadata refused (ValueError), redirects not followed."""
    refuse_metadata_url(request.full_url)
    return urllib.request.build_opener(NoRedirect).open(request, timeout=timeout)  # noqa: S310 - checked above
