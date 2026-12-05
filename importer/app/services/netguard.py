"""Outbound network policy for the importer: proxy only, and no plaintext DNS.

Proxy (PROXY_URL, e.g. http://10.38.1.2:8119):
  yt-dlp sends every request through it, and its native downloader is forced so
  ffmpeg never fetches anything itself. As a backstop, the guard refuses any
  socket connection to a public address while a proxy is set: only the proxy
  and private or loopback addresses (the tastebud container) are allowed. A bug,
  a plugin or a library that ignores the proxy fails instead of leaking. There
  is no fallback to a direct connection when the proxy is down.

DNS:
  Names are never looked up with plaintext DNS. Container names without a dot
  (tastebud) and localhost go to Docker's embedded resolver, which answers them
  on the host. Every other name is resolved with DNS over HTTPS (DOH_URLS),
  through the proxy when one is set. The DoH endpoints are IP addresses, so no
  lookup is needed to reach them. If DoH fails the lookup fails: no fallback.
  (With a proxy, source names are resolved by the proxy and never looked up here.)

Per source:
  A source can be set to skip the proxy (tastebud's admin menu). The importer runs
  that source's job inside direct(), which lets that thread (only) connect
  directly and send its DoH lookups directly. Everything else stays guarded, and
  anything unsure (an unknown source, tastebud unreachable) uses the proxy.
"""

from __future__ import annotations

import ipaddress
import logging
import os
import socket
import threading
import time
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlsplit

import httpx

log = logging.getLogger(__name__)

DEFAULT_DOH_URLS = ("https://1.1.1.1/dns-query", "https://8.8.8.8/resolve")
_RECORD_TYPES = {socket.AF_INET: ("A", 1), socket.AF_INET6: ("AAAA", 28)}
_MIN_TTL = 30
_MAX_TTL = 3600
_NEGATIVE_TTL = 60

_original_getaddrinfo = socket.getaddrinfo
_original_gethostbyname = socket.gethostbyname
_original_gethostbyname_ex = socket.gethostbyname_ex
_original_connect = socket.socket.connect
_original_connect_ex = socket.socket.connect_ex

_lock = threading.Lock()
_active: Guard | None = None
_local = threading.local()


class NetworkPolicyError(ConnectionRefusedError):
    """A connection the policy doesn't allow (a direct connection while a proxy is set)."""


class ConfigError(ValueError):
    pass


def proxy_address(proxy_url: str) -> tuple[str, int]:
    parts = urlsplit(proxy_url)
    if parts.scheme not in ("http", "https", "socks5", "socks5h") or not parts.hostname:
        raise ConfigError("PROXY_URL must look like http://10.38.1.2:8119")
    port = parts.port or (
        443 if parts.scheme == "https" else 1080 if "socks" in parts.scheme else 80
    )
    return parts.hostname, port


def redact(proxy_url: str) -> str:
    """The proxy URL without any username or password, for showing in the admin menu."""
    if not proxy_url:
        return ""
    parts = urlsplit(proxy_url)
    host = parts.hostname or ""
    if ":" in host:
        host = f"[{host}]"
    return f"{parts.scheme}://{host}" + (f":{parts.port}" if parts.port else "")


def check_doh_urls(urls: Sequence[str]) -> list[str]:
    """DoH endpoints must be https:// with an IP address, so reaching them needs no lookup."""
    clean = [u.strip() for u in urls if u.strip()]
    if not clean:
        raise ConfigError("DOH_URLS needs at least one DNS-over-HTTPS endpoint.")
    for url in clean:
        parts = urlsplit(url)
        if parts.scheme != "https" or not parts.hostname or not _is_ip(parts.hostname):
            raise ConfigError(f"DoH endpoint {url!r} must be https:// with an IP address.")
    return clean


def _is_ip(host: str) -> bool:
    try:
        ipaddress.ip_address(host.split("%", 1)[0])
    except ValueError:
        return False
    return True


_SERVICES = {"http": 80, "https": 443, "socks": 1080}


def _service_port(name: str) -> int:
    if name in _SERVICES:
        return _SERVICES[name]
    try:
        return socket.getservbyname(name)
    except OSError:
        raise socket.gaierror(socket.EAI_SERVICE, f"Unknown service {name}") from None


def is_internal_name(host: str) -> bool:
    """Names Docker's embedded DNS answers on the host: container names and localhost."""
    host = host.rstrip(".").lower()
    return "." not in host or host == "localhost" or host.endswith(".localhost")


# --- DNS over HTTPS ------------------------------------------------------------------------


@dataclass
class DohResolver:
    urls: list[str]
    proxy_url: str = ""
    timeout: float = 5.0
    transport: httpx.BaseTransport | None = None
    clock: Callable[[], float] = time.monotonic
    _cache: dict[tuple[str, str], tuple[float, list[str]]] = field(default_factory=dict)
    _clients: dict[bool, httpx.Client] = field(default_factory=dict)

    def client(self) -> httpx.Client:
        """Through the proxy, unless this thread is running a direct source."""
        via_proxy = bool(self.proxy_url) and not is_direct()
        if via_proxy not in self._clients:
            self._clients[via_proxy] = httpx.Client(
                # (A test transport replaces the network, proxy included.)
                proxy=self.proxy_url if via_proxy and not self.transport else None,
                timeout=self.timeout,
                trust_env=False,
                transport=self.transport,
                headers={"Accept": "application/dns-json"},
            )
        return self._clients[via_proxy]

    def resolve(self, name: str, rtype: str) -> list[str]:
        """Addresses for a name ("A" or "AAAA"). [] if it has none; gaierror if DoH fails."""
        name = name.rstrip(".").lower()
        key = (name, rtype)
        now = self.clock()
        cached = self._cache.get(key)
        if cached and cached[0] > now:
            return list(cached[1])
        wanted = 1 if rtype == "A" else 28
        last_error: Exception | None = None
        for url in self.urls:
            try:
                response = self.client().get(url, params={"name": name, "type": rtype})
                response.raise_for_status()
                data = response.json()
            except (httpx.HTTPError, ValueError) as exc:
                last_error = exc
                continue
            status = data.get("Status")
            if status == 3:  # NXDOMAIN
                self._cache[key] = (now + _NEGATIVE_TTL, [])
                return []
            if status != 0:
                last_error = RuntimeError(f"DoH status {status}")
                continue
            answers = [a for a in data.get("Answer") or [] if a.get("type") == wanted]
            addresses = [str(a["data"]) for a in answers if _is_ip(str(a.get("data", "")))]
            ttl = min((int(a.get("TTL", _MIN_TTL)) for a in answers), default=_NEGATIVE_TTL)
            self._cache[key] = (now + max(_MIN_TTL, min(ttl, _MAX_TTL)), addresses)
            return addresses
        log.warning("DNS over HTTPS failed for %s: %s", name, type(last_error).__name__)
        raise socket.gaierror(socket.EAI_AGAIN, f"DNS over HTTPS lookup failed for {name}")


# --- the guard ------------------------------------------------------------------------------


@dataclass
class Guard:
    resolver: DohResolver
    proxy: tuple[str, int] | None = None
    blocked: int = 0

    # DNS

    def getaddrinfo(
        self,
        host: Any,
        port: Any,
        family: int = 0,
        type: int = 0,
        proto: int = 0,
        flags: int = 0,
    ) -> list[Any]:
        if host is None or isinstance(host, bytes):
            host = host.decode() if isinstance(host, bytes) else host
        if host is None or _is_ip(host) or is_internal_name(host):
            return _original_getaddrinfo(host, port, family, type, proto, flags)
        if isinstance(port, str):
            port = int(port) if port.isdigit() else _service_port(port)
        port = port or 0
        families = [family] if family in _RECORD_TYPES else [socket.AF_INET, socket.AF_INET6]
        socktype = type or socket.SOCK_STREAM
        result = []
        for fam in families:
            rtype, _ = _RECORD_TYPES[fam]
            for address in self.resolver.resolve(host, rtype):
                sockaddr = (address, port) if fam == socket.AF_INET else (address, port, 0, 0)
                result.append((fam, socktype, proto, "", sockaddr))
        if not result:
            raise socket.gaierror(socket.EAI_NONAME, f"No address for {host}")
        return result

    def gethostbyname(self, host: str) -> str:
        return self.getaddrinfo(host, None, socket.AF_INET)[0][4][0]

    def gethostbyname_ex(self, host: str) -> tuple[str, list[str], list[str]]:
        if _is_ip(host) or is_internal_name(host):
            return _original_gethostbyname_ex(host)
        addresses = [r[4][0] for r in self.getaddrinfo(host, None, socket.AF_INET)]
        return host, [], addresses

    # connections

    def check(self, address: Any) -> Any:
        """Raise if this destination isn't allowed. Returns the address (hostnames resolved)."""
        if not isinstance(address, tuple) or len(address) < 2 or not isinstance(address[0], str):
            return address  # Unix sockets and the like
        host, port = address[0], address[1]
        if not _is_ip(host):
            host = self.getaddrinfo(host, port, 0, socket.SOCK_STREAM)[0][4][0]
            address = (host, port, *address[2:])
        if self.proxy is None or is_direct():
            return address
        ip = ipaddress.ip_address(host.split("%", 1)[0])
        if (host, port) == self.proxy or not ip.is_global:
            return address
        self.blocked += 1
        log.error("Blocked a direct connection to %s:%s (a proxy is set)", host, port)
        raise NetworkPolicyError(
            f"Blocked a direct connection to {host}:{port}: all traffic must go through the proxy."
        )


@contextmanager
def direct() -> Iterator[None]:
    """Let this thread skip the proxy (a source set to connect directly). DNS stays on HTTPS."""
    previous = getattr(_local, "direct", False)
    _local.direct = True
    try:
        yield
    finally:
        _local.direct = previous


def is_direct() -> bool:
    return getattr(_local, "direct", False)


def _guarded_connect(sock: socket.socket, address: Any) -> None:
    guard = _active
    if guard is not None and sock.family in (socket.AF_INET, socket.AF_INET6):
        address = guard.check(address)
    return _original_connect(sock, address)


def _guarded_connect_ex(sock: socket.socket, address: Any) -> int:
    guard = _active
    if guard is not None and sock.family in (socket.AF_INET, socket.AF_INET6):
        address = guard.check(address)
    return _original_connect_ex(sock, address)


def _getaddrinfo(*args: Any, **kwargs: Any) -> list[Any]:
    guard = _active
    if guard is None:
        return _original_getaddrinfo(*args, **kwargs)
    return guard.getaddrinfo(*args, **kwargs)


def _gethostbyname(host: str) -> str:
    guard = _active
    return guard.gethostbyname(host) if guard else _original_gethostbyname(host)


def _gethostbyname_ex(host: str) -> tuple[str, list[str], list[str]]:
    guard = _active
    return guard.gethostbyname_ex(host) if guard else _original_gethostbyname_ex(host)


def install(
    proxy_url: str = "",
    doh_urls: Sequence[str] = DEFAULT_DOH_URLS,
    *,
    no_proxy: Sequence[str] = (),
    transport: httpx.BaseTransport | None = None,
    set_env: bool = True,
) -> Guard:
    """Turn the policy on for this process (idempotent; the latest settings win)."""
    global _active
    proxy = proxy_address(proxy_url) if proxy_url else None
    if proxy is not None and not _is_ip(proxy[0]) and not is_internal_name(proxy[0]):
        raise ConfigError(
            "Give PROXY_URL as an IP address (or a container name), not a public name."
        )
    guard = Guard(
        resolver=DohResolver(check_doh_urls(doh_urls), proxy_url, transport=transport),
        proxy=proxy,
    )
    with _lock:
        _active = guard
        socket.getaddrinfo = _getaddrinfo
        socket.gethostbyname = _gethostbyname
        socket.gethostbyname_ex = _gethostbyname_ex
        socket.socket.connect = _guarded_connect  # type: ignore[method-assign]
        socket.socket.connect_ex = _guarded_connect_ex  # type: ignore[method-assign]
    if set_env:
        _set_process_env(proxy_url, no_proxy)
    log.info(
        "Network: %s; DNS over HTTPS via %s",
        f"all traffic through {redact(proxy_url)}" if proxy_url else "no proxy",
        ", ".join(guard.resolver.urls),
    )
    return guard


def uninstall() -> None:
    global _active
    with _lock:
        _active = None
        socket.getaddrinfo = _original_getaddrinfo
        socket.gethostbyname = _original_gethostbyname
        socket.gethostbyname_ex = _original_gethostbyname_ex
        socket.socket.connect = _original_connect  # type: ignore[method-assign]
        socket.socket.connect_ex = _original_connect_ex  # type: ignore[method-assign]


def active() -> Guard | None:
    return _active


def _set_process_env(proxy_url: str, no_proxy: Sequence[str]) -> None:
    """So child processes (pip, Deno) use the proxy too, and Deno never checks for updates."""
    os.environ["DENO_NO_UPDATE_CHECK"] = "1"
    os.environ["DENO_NO_PROMPT"] = "1"
    names = ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy")
    if proxy_url:
        for name in names:
            os.environ[name] = proxy_url
        skip = ",".join(dict.fromkeys(["localhost", "127.0.0.1", "::1", *no_proxy]))
        os.environ["NO_PROXY"] = skip
        os.environ["no_proxy"] = skip
    else:
        for name in names:
            os.environ.pop(name, None)
