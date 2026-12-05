"""The network guard: proxy only (no leaks) and DNS over HTTPS only (no plaintext DNS)."""

from __future__ import annotations

import os
import socket
from collections.abc import Iterator
from pathlib import Path

import httpx
import pytest

from app.services import netguard
from app.services.downloader import YtDlpDownloader
from tests.conftest import make_settings

PROXY = "http://10.38.1.2:8119"


@pytest.fixture(autouse=True)
def _restore() -> Iterator[None]:
    saved = dict(os.environ)
    yield
    netguard.uninstall()
    os.environ.clear()
    os.environ.update(saved)


class FakeDoh:
    """Answers like Cloudflare's JSON API and counts the questions."""

    def __init__(self, fail: bool = False) -> None:
        self.asked: list[tuple[str, str, str]] = []
        self.fail = fail

    def __call__(self, request: httpx.Request) -> httpx.Response:
        name = request.url.params["name"]
        rtype = request.url.params["type"]
        self.asked.append((request.url.host, name, rtype))
        if self.fail:
            return httpx.Response(503)
        if name == "missing.example":
            return httpx.Response(200, json={"Status": 3})
        records = {
            "A": [
                {"type": 5, "data": "edge.example.", "TTL": 60},
                {"type": 1, "data": "93.184.216.34", "TTL": 300},
            ],
            "AAAA": [{"type": 28, "data": "2606:2800:220:1::1", "TTL": 300}],
        }
        return httpx.Response(200, json={"Status": 0, "Answer": records[rtype]})


def install(
    proxy: str = "", doh: FakeDoh | None = None, **kwargs
) -> tuple[netguard.Guard, FakeDoh]:
    doh = doh or FakeDoh()
    guard = netguard.install(proxy, transport=httpx.MockTransport(doh), **kwargs)
    return guard, doh


def no_system_dns(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Make the real resolver fail loudly if anything reaches it for an outside name."""
    calls: list[str] = []
    original = netguard._original_getaddrinfo

    def system(host, *args, **kwargs):
        calls.append(host)
        if host and "." in str(host) and not netguard._is_ip(str(host)):
            raise AssertionError(f"plaintext DNS lookup for {host}")
        return original(host, *args, **kwargs)

    monkeypatch.setattr(netguard, "_original_getaddrinfo", system)
    return calls


# --- DNS ------------------------------------------------------------------------------------


def test_outside_names_resolve_over_https_only(monkeypatch: pytest.MonkeyPatch) -> None:
    no_system_dns(monkeypatch)
    _, doh = install()
    result = socket.getaddrinfo("www.youtube.com", 443)
    assert [(r[0], r[4][0]) for r in result] == [
        (socket.AF_INET, "93.184.216.34"),
        (socket.AF_INET6, "2606:2800:220:1::1"),
    ]
    assert result[0][4] == ("93.184.216.34", 443)
    assert doh.asked == [
        ("1.1.1.1", "www.youtube.com", "A"),
        ("1.1.1.1", "www.youtube.com", "AAAA"),
    ]
    # Cached for the record's TTL.
    socket.getaddrinfo("www.youtube.com", "https", socket.AF_INET)
    assert len(doh.asked) == 2
    assert socket.gethostbyname("WWW.YouTube.com.") == "93.184.216.34"


def test_doh_failure_never_falls_back_to_plaintext(monkeypatch: pytest.MonkeyPatch) -> None:
    no_system_dns(monkeypatch)
    _, doh = install(doh=FakeDoh(fail=True))
    with pytest.raises(socket.gaierror):
        socket.getaddrinfo("www.youtube.com", 443)
    # Tried both endpoints, over HTTPS, and nothing else.
    assert {host for host, _, _ in doh.asked} == {"1.1.1.1", "8.8.8.8"}


def test_unknown_names_fail(monkeypatch: pytest.MonkeyPatch) -> None:
    no_system_dns(monkeypatch)
    install()
    with pytest.raises(socket.gaierror):
        socket.getaddrinfo("missing.example", 443)


def test_container_names_and_literals_use_docker_dns(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[str] = []

    def docker_dns(host, port, *args, **kwargs):
        calls.append(host)
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("172.20.0.3", port))]

    monkeypatch.setattr(netguard, "_original_getaddrinfo", docker_dns)
    _, doh = install()
    socket.getaddrinfo("localhost", 80)
    socket.getaddrinfo("127.0.0.1", 80)
    socket.getaddrinfo("tastebud", 8000)
    assert calls == ["localhost", "127.0.0.1", "tastebud"]
    assert doh.asked == []


@pytest.mark.parametrize(
    "urls",
    [[], ["http://1.1.1.1/dns-query"], ["https://cloudflare-dns.com/dns-query"]],
)
def test_doh_endpoints_must_be_https_ip_addresses(urls: list[str]) -> None:
    with pytest.raises(netguard.ConfigError):
        netguard.install("", urls)


# --- proxy ----------------------------------------------------------------------------------


def test_direct_connections_are_blocked_while_a_proxy_is_set() -> None:
    guard, _ = install(PROXY)
    for address in [("93.184.216.34", 443), ("2606:2800:220:1::1", 443)]:
        family = socket.AF_INET6 if ":" in address[0] else socket.AF_INET
        with (
            socket.socket(family, socket.SOCK_STREAM) as sock,
            pytest.raises(netguard.NetworkPolicyError),
        ):
            sock.connect(address)
    # Hostnames passed straight to connect() are resolved (over HTTPS) and checked too.
    with socket.socket() as sock, pytest.raises(netguard.NetworkPolicyError):
        sock.connect_ex(("www.youtube.com", 443))
    with pytest.raises(netguard.NetworkPolicyError):
        socket.create_connection(("www.youtube.com", 443), timeout=1)
    assert guard.blocked == 5  # create_connection tried the IPv4 and the IPv6 address


def test_proxy_and_private_addresses_are_allowed() -> None:
    guard, _ = install(PROXY)
    assert guard.check(("10.38.1.2", 8119)) == ("10.38.1.2", 8119)
    assert guard.check(("172.20.0.3", 8000)) == ("172.20.0.3", 8000)
    # A real connection to a private address goes through.
    server = socket.socket()
    server.bind(("127.0.0.1", 0))
    server.listen(1)
    with server, socket.create_connection(server.getsockname(), timeout=2):
        pass
    assert guard.blocked == 0


def test_without_a_proxy_direct_connections_are_allowed() -> None:
    guard, _ = install("")
    assert guard.check(("93.184.216.34", 443)) == ("93.184.216.34", 443)


def test_httpx_through_the_guard_cannot_go_direct() -> None:
    install(PROXY)
    with httpx.Client(trust_env=False) as client, pytest.raises(httpx.ConnectError):
        client.get("https://93.184.216.34/")


def test_child_processes_get_the_proxy() -> None:
    install(PROXY, no_proxy=["tastebud"])
    assert os.environ["HTTPS_PROXY"] == PROXY
    assert os.environ["https_proxy"] == PROXY
    assert "tastebud" in os.environ["NO_PROXY"].split(",")
    assert os.environ["DENO_NO_UPDATE_CHECK"] == "1"
    install("")
    assert "HTTPS_PROXY" not in os.environ


@pytest.mark.parametrize(
    "bad", ["10.38.1.2:8119", "ftp://10.38.1.2:21", "http://proxy.example.com:8119"]
)
def test_bad_proxy_urls(bad: str) -> None:
    with pytest.raises(netguard.ConfigError):
        netguard.install(bad)


def test_redact() -> None:
    assert netguard.redact("http://user:pw@10.38.1.2:8119") == "http://10.38.1.2:8119"
    assert netguard.redact("") == ""


def test_uninstall_restores_the_socket_module() -> None:
    install(PROXY)
    netguard.uninstall()
    assert socket.getaddrinfo is netguard._original_getaddrinfo
    assert socket.socket.connect is netguard._original_connect


# --- yt-dlp -----------------------------------------------------------------------------------


def test_ytdlp_uses_the_proxy_and_its_own_downloader(tmp_path: Path) -> None:
    settings = make_settings(tmp_path, proxy_url=PROXY)
    opts = YtDlpDownloader(settings, lambda line: None)._base_opts()
    assert opts["proxy"] == PROXY
    assert opts["external_downloader"] == {"default": "native"}
    plain = YtDlpDownloader(make_settings(tmp_path), lambda line: None)._base_opts()
    assert plain["proxy"] == ""  # direct, and never HTTPS_PROXY from the environment
    assert plain["external_downloader"] == {"default": "native"}


# --- per source -----------------------------------------------------------------------------


def test_direct_lets_only_this_thread_skip_the_proxy() -> None:
    import threading

    guard, _ = install(PROXY)
    with netguard.direct():
        assert netguard.is_direct()
        assert guard.check(("93.184.216.34", 443)) == ("93.184.216.34", 443)
        # Another thread at the same moment is still held to the proxy.
        errors: list[Exception] = []

        def other() -> None:
            try:
                guard.check(("93.184.216.34", 443))
            except netguard.NetworkPolicyError as exc:
                errors.append(exc)

        thread = threading.Thread(target=other)
        thread.start()
        thread.join()
        assert len(errors) == 1
    assert not netguard.is_direct()
    with pytest.raises(netguard.NetworkPolicyError):
        guard.check(("93.184.216.34", 443))


def test_doh_goes_direct_only_for_a_direct_source() -> None:
    resolver = netguard.DohResolver(list(netguard.DEFAULT_DOH_URLS), PROXY)
    proxied = resolver.client()
    with netguard.direct():
        plain = resolver.client()
    assert proxied is not plain
    assert proxied._mounts and not plain._mounts  # only the first goes through the proxy
    # With no proxy configured there is only the direct client.
    bare = netguard.DohResolver(list(netguard.DEFAULT_DOH_URLS))
    assert not bare.client()._mounts
