"""Shared fixtures for the offline tool-layer tests.

`portal` swaps the client factories of common.py for a FakeClient so tools
run against canned responses (no network); `call` drives tools through
mcp.call_tool on the session-scoped server (create_server()), exercising
tool registration and argument schemas.

`offline_only` (autouse) makes the "tests are offline only" rule mechanical
for every test: name resolution and connects are refused for anything but
loopback, and GUAP_SESSION_PATH points into the test's own tmp directory.
A test whose stub misses the code path fails loudly inside the suite
instead of quietly reaching the portal with the teacher's stored cookie.
"""

from __future__ import annotations

import ipaddress
import json
import socket
from typing import Any

import pytest
from fake_portal import FakeClient

from guap_teacher_mcp import common, server

# Message carried by every refusal of the offline guard; the meta-tests
# in tests/test_offline_guard.py assert on it.
_GUARD_MESSAGE = "network access from a test: the suite is offline only"

# Hosts that stay on the machine even after name resolution.
_LOCAL_HOSTS = frozenset({"", "localhost"})


def _is_loopback_host(host: object) -> bool:
    """True for hosts the guard lets through: None/"" (local binding),
    "localhost", or any loopback IP (127.0.0.0/8, ::1)."""
    if host is None:
        return True
    if isinstance(host, bytes):
        try:
            host = host.decode("ascii")
        except UnicodeDecodeError:
            return False
    if not isinstance(host, str):
        return False
    if host.lower() in _LOCAL_HOSTS:
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _is_loopback_address(address: object) -> bool:
    """True for connect() targets that stay on the machine.

    INET addresses are tuples whose first element is a host; any other
    shape (an AF_UNIX path, for example) passes untouched.
    """
    if not isinstance(address, tuple):
        return True
    if not address:
        return True  # malformed: let the real connect produce its own error
    return _is_loopback_host(address[0])


@pytest.fixture(autouse=True)
def offline_only(monkeypatch, tmp_path):
    """Refuse network access and the real session file for every test.

    - GUAP_SESSION_PATH points at tmp_path/"session.json": it never exists
      unless the test itself creates it, so no test can read the teacher's
      stored cookie (load_cookie_string answers "no session" there).
    - socket.getaddrinfo / gethostbyname / gethostbyname_ex / gethostbyaddr
      raise for every host but loopback: a test that tries to reach the
      portal fails on name resolution, before anything leaves the machine.
    - socket.socket.connect / connect_ex apply the same rule by address:
      loopback targets pass (the Windows event loop is built on a loopback
      socket pair, and asyncio.run must keep working), everything else
      raises; non-INET address families (AF_UNIX) are untouched.

    The originals are kept in closure names so the wrappers delegate.
    """
    monkeypatch.setenv("GUAP_SESSION_PATH", str(tmp_path / "session.json"))

    real_getaddrinfo = socket.getaddrinfo
    real_gethostbyname = socket.gethostbyname
    real_gethostbyname_ex = socket.gethostbyname_ex
    real_gethostbyaddr = socket.gethostbyaddr
    real_connect = socket.socket.connect
    real_connect_ex = socket.socket.connect_ex

    def refuse() -> RuntimeError:
        return RuntimeError(_GUARD_MESSAGE)

    def getaddrinfo(host, *args, **kwargs):
        if not _is_loopback_host(host):
            raise refuse()
        return real_getaddrinfo(host, *args, **kwargs)

    def connect(self, address):
        if not _is_loopback_address(address):
            raise refuse()
        return real_connect(self, address)

    def connect_ex(self, address):
        if not _is_loopback_address(address):
            raise refuse()
        return real_connect_ex(self, address)

    def gethostbyname(host):
        if not _is_loopback_host(host):
            raise refuse()
        return real_gethostbyname(host)

    def gethostbyname_ex(host):
        if not _is_loopback_host(host):
            raise refuse()
        return real_gethostbyname_ex(host)

    def gethostbyaddr(address):
        if not _is_loopback_host(address):
            raise refuse()
        return real_gethostbyaddr(address)

    monkeypatch.setattr(socket, "getaddrinfo", getaddrinfo)
    monkeypatch.setattr(socket, "gethostbyname", gethostbyname)
    monkeypatch.setattr(socket, "gethostbyname_ex", gethostbyname_ex)
    monkeypatch.setattr(socket, "gethostbyaddr", gethostbyaddr)
    monkeypatch.setattr(socket.socket, "connect", connect)
    monkeypatch.setattr(socket.socket, "connect_ex", connect_ex)


@pytest.fixture(scope="session")
def mcp():
    """The MCP server under test, built once per session by the factory.

    create_server() (not a module-level instance) is the only way a
    server exists since F20; the tools it registers are plain functions
    from the tools_* modules, so one instance serves the whole session.
    """
    return server.create_server()


@pytest.fixture
def portal(tmp_path, monkeypatch) -> FakeClient:
    """A FakeClient wired into common.py in place of the real GuapClient.

    The real _authed_client stays in place — its _portal_lock and the
    shared-client logic (F11/F12) cover every tool call the same way they
    do in production. Only the pieces under it are swapped: the stored
    cookie (load_cookie_string) answers a fixed value and GuapClient
    builds the fake; _get_client is patched for discover_teacher_routes,
    which builds its own raw client. The module-level shared client is
    reset around the test so nothing leaks between tests. Downloads
    (GUAP_DOWNLOAD_DIR) are redirected to tmp_path/"downloads" so nothing
    lands in the workspace during tests.
    """
    fake = FakeClient()
    monkeypatch.setattr(common, "load_cookie_string", lambda: "PHPSESSID=offline-test")
    monkeypatch.setattr(common, "GuapClient", lambda cookie: fake)
    monkeypatch.setattr(common, "_get_client", lambda: fake)
    monkeypatch.setenv("GUAP_DOWNLOAD_DIR", str(tmp_path / "downloads"))
    common._shared_client_obj = None
    common._shared_client_cookie = None
    yield fake
    common._shared_client_obj = None
    common._shared_client_cookie = None
    fake.close()


@pytest.fixture
def call(mcp):
    """Sync handle on the async MCP dispatch: await call(name, **arguments).

    Returns the parsed JSON payload of the tool (content[0].text); SDK
    errors (unknown tool, bad arguments) and tool crashes propagate as
    exceptions from mcp.call_tool.
    """

    async def _call(name: str, /, **arguments: Any) -> object:
        result = await mcp.call_tool(name, arguments)
        return json.loads(result.content[0].text)

    return _call
