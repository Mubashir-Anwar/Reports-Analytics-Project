"""Every HTTP call the server makes to an address a person typed goes through here.

    check_url(url)            a webhook / delivery / automation / flow URL: http(s), no user:password, ≤ 500 characters,
                              not internal (unless REPORTING_WEBHOOK_ALLOW_PRIVATE=true), never cloud metadata
    check_host(host, port, …) the same address rules for a caller with its own setting (connectors/webapi.py)
    open_url(request, t, …)   the call: the address it connects to is the address that was checked, redirects not
                              followed, a time-out always
    refuse_metadata_url(url)  only the metadata rule (data sources on the own network are fine)

Cloud metadata: on AWS, Azure, Google Cloud, Oracle and most other clouds, http://169.254.169.254 (and fd00:ec2::254)
hands out the machine's own credentials to whoever asks from inside it. A URL that points there (directly, by a host
name that resolves there, or by a redirect) would let a user read them. Databases and tools on the own network stay
allowed: they are never on a link-local address.

A host name is resolved ONCE per connection: every address of the answer is checked, and the socket goes to one of those
addresses. A name that answers with a public address for the check and an internal one a moment later ("DNS rebinding")
gains nothing. TLS still checks the certificate against the host name.

Proxy variables (HTTP_PROXY, HTTPS_PROXY) are ignored, because a proxy would look the name up again itself.
REPORTING_OUTBOUND_PROXY=true uses them: that proxy must then refuse internal addresses.
"""
from __future__ import annotations

import http.client
import ipaddress
import os
import socket
import urllib.error
import urllib.request
from typing import Any
from urllib.parse import urlparse

METADATA_HOSTS = {"metadata", "metadata.google.internal", "metadata.goog", "instance-data", "instance-data.ec2.internal"}
# not link-local, but the same thing: AWS (IPv6), Google Cloud (IPv6), Alibaba Cloud, Oracle Cloud, Azure's host agent
METADATA_ADDRESSES = {ipaddress.ip_address(a) for a in ("fd00:ec2::254", "fd20:ce::254", "100.100.100.200", "192.0.0.192",
                                                        "168.63.129.16")}
NAT64 = ipaddress.ip_network("64:ff9b::/96")
MAX_URL = 500


def _forms(address: str) -> list[Any]:
    """The address, and the IPv4 address inside an IPv6 one (::ffff:1.2.3.4, 6to4, NAT64, Teredo). [] when not an IP."""
    try:
        ip = ipaddress.ip_address(str(address).split("%", 1)[0])
    except ValueError:
        return []
    found: list[Any] = [ip]
    if isinstance(ip, ipaddress.IPv6Address):
        found += [inner for inner in (ip.ipv4_mapped, ip.sixtofour, ip.teredo[1] if ip.teredo else None) if inner]
        if ip in NAT64 or int(ip) >> 32 == 0:               # 64:ff9b::a.b.c.d and the old ::a.b.c.d
            found.append(ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF))
    return found


def is_metadata(address: str) -> bool:
    return any(ip.is_link_local or ip in METADATA_ADDRESSES for ip in _forms(address))


def is_internal(address: str) -> bool:
    """Not an address of the public internet: private, loopback, carrier NAT, reserved, multicast, … (or unreadable)."""
    forms = _forms(address)
    public = forms[-1:] if len(forms) > 1 else forms        # ::ffff:8.8.8.8 is as public as 8.8.8.8
    return not forms or is_metadata(address) or any(not ip.is_global or ip.is_multicast or ip.is_reserved or ip.is_unspecified
                                                    for ip in public)


def _addresses(host: str, port: int | None) -> set[str] | None:
    literal = host.split("%", 1)[0]              # fe80::1%eth0: the zone says which network card, not which address
    if ":" in literal and _forms(literal):
        return {literal}
    try:
        return {info[4][0] for info in socket.getaddrinfo(host, port or 80, type=socket.SOCK_STREAM)}
    except (OSError, UnicodeError):                          # UnicodeError: a host name no DNS can hold
        return None


def _clean_host(host: str | None) -> str:
    return str(host or "").strip().strip("[]").rstrip(".").lower()


class HostNotFound(ValueError):
    """The name is not known (a typing mistake, or no DNS): an ordinary network error, not a refusal."""


def check_host(host: str | None, port: int | None, *, allow_private: bool, what: str = "The host",
               setting: str = "") -> list[str]:
    """The addresses the server may connect to for this host, or ValueError. Nothing is resolved twice."""
    name = _clean_host(host)
    if not name:
        raise ValueError(f"{what} has no name")
    if name in METADATA_HOSTS:
        raise ValueError(f"{name} is the cloud metadata service; the server does not call it")
    found = _addresses(name, port)
    if not found:
        raise HostNotFound(f"{what} {name} cannot be found")
    for address in found:                                    # one bad address is enough: the next call may get that one
        if is_metadata(address):
            raise ValueError(f"{name} is a link-local address ({address}), such as the cloud metadata service; "
                             "the server does not call it")
        if not allow_private and is_internal(address):
            raise ValueError(f"{what} {name} is an internal address ({address})"
                             + (f"; set {setting}=true to allow sites on your own network" if setting else ""))
    return sorted(found, key=lambda item: (":" in item, item))            # IPv4 first


def refuse_metadata(host: str | None, port: int | None = None) -> None:
    """ValueError when the host is (or resolves to) a cloud metadata / link-local address."""
    name = _clean_host(host)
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
    """Webhooks, automations, flows and deliveries only; a Web API data source has its own setting."""
    return os.getenv("REPORTING_WEBHOOK_ALLOW_PRIVATE", "").strip().lower() == "true"


def check_url(url: str) -> str:
    """A URL the server may call for a webhook, an automation, a flow or a delivery; else ValueError with the reason."""
    try:
        parsed = urlparse(str(url or "").strip())
        port = parsed.port
    except ValueError:
        raise ValueError("The webhook URL is not a valid address") from None
    if parsed.scheme not in ("https", "http") or not parsed.hostname:
        raise ValueError("The webhook URL must start with https:// (or http://) and name a host")
    if parsed.username or parsed.password:
        raise ValueError("Put no user name or password in the webhook URL; the call is signed instead")
    if "/…" in str(url):
        raise ValueError("This is only the beginning of the address: paste the whole webhook URL again")
    if len(url) > MAX_URL:
        raise ValueError("The webhook URL is too long")
    port = port or (443 if parsed.scheme == "https" else 80)
    if private_allowed():
        refuse_metadata(parsed.hostname, port)        # never, even with REPORTING_WEBHOOK_ALLOW_PRIVATE=true
    else:
        check_host(parsed.hostname, port, allow_private=False, what="The webhook host", setting="REPORTING_WEBHOOK_ALLOW_PRIVATE")
    return str(url).strip()


class NoRedirect(urllib.request.HTTPRedirectHandler):
    """A redirect is an answer, not an instruction: the call never goes on to another address."""
    def redirect_request(self, *_args: Any, **_kwargs: Any) -> None:
        return None


def _connector(allow_private: bool) -> Any:
    """What http.client uses to open its socket: resolve once, check every address, connect to a checked one."""
    def connect(where: tuple[str, int], timeout: Any = socket._GLOBAL_DEFAULT_TIMEOUT, source_address: Any = None, **_kw: Any) -> socket.socket:
        host, port = where
        try:
            addresses = check_host(host, port, allow_private=allow_private)
        except HostNotFound as exc:
            raise OSError(str(exc)) from None
        failure: OSError | None = None
        for address in addresses:
            try:
                return socket.create_connection((address, port), timeout, source_address)
            except OSError as exc:
                failure = exc
        raise failure or OSError(f"{host} cannot be reached")
    return connect


def _opener(allow_private: bool) -> Any:
    connect = _connector(allow_private)

    class Http(http.client.HTTPConnection):
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            super().__init__(*args, **kwargs)
            self._create_connection = connect

    class Https(http.client.HTTPSConnection):                # the certificate is checked against the host name
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            super().__init__(*args, **kwargs)
            self._create_connection = connect

    class HttpHandler(urllib.request.HTTPHandler):
        def http_open(self, request: Any) -> Any:
            return self.do_open(Http, request)

    class HttpsHandler(urllib.request.HTTPSHandler):
        def https_open(self, request: Any) -> Any:
            return self.do_open(Https, request, context=self._context)

    return urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect, HttpHandler, HttpsHandler)


def open_url(request: urllib.request.Request, timeout: float, *, allow_private: bool = True) -> Any:
    """urlopen for an address a person typed: cloud metadata refused (ValueError), internal addresses too unless
    allow_private, redirects not followed, and the connection goes to the very address that was checked."""
    parsed = urlparse(request.full_url)
    if parsed.scheme not in ("https", "http"):
        raise ValueError("Only http and https addresses are called")
    refuse_metadata(parsed.hostname, _port(parsed))
    if os.getenv("REPORTING_OUTBOUND_PROXY", "").strip().lower() == "true":
        if not allow_private:
            check_host(parsed.hostname, _port(parsed) or (443 if parsed.scheme == "https" else 80), allow_private=False)
        return urllib.request.build_opener(NoRedirect).open(request, timeout=timeout)  # noqa: S310 - checked above
    try:
        return _opener(allow_private).open(request, timeout=timeout)  # noqa: S310 - checked at the connection
    except http.client.HTTPException as exc:             # not an OSError: an answer that is no HTTP, a host no URL may have
        raise urllib.error.URLError(f"not a proper HTTP answer ({type(exc).__name__})") from None
