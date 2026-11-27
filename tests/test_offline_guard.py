"""Meta-tests for the offline guard installed by the autouse fixture
`offline_only` (tests/conftest.py).

The guard enforces the "tests are offline only" rule by construction: any
attempt to reach the portal must fail inside the suite, before anything
leaves the machine — name resolution is refused first — while loopback
traffic and the asyncio event loop keep working, and the teacher's real
session file is out of reach (GUAP_SESSION_PATH lives in the test's tmp
directory). Hosts here: only pro.guap.ru (allowlisted in
tests/test_fixture_hygiene.py) and loopback.
"""

from __future__ import annotations

import asyncio
import socket

import httpx
import pytest

from guap_teacher_mcp import auth

# Substring of the guard's message (tests/conftest.py, _GUARD_MESSAGE).
_GUARD_MESSAGE = "the suite is offline only"


def _guard_runtime_error(exc: BaseException) -> RuntimeError | None:
    """The RuntimeError carrying the guard's message, if any, in exc
    itself or somewhere in its __cause__/__context__ chain."""
    node: BaseException | None = exc
    seen: set[int] = set()
    while node is not None and id(node) not in seen:
        if isinstance(node, RuntimeError) and _GUARD_MESSAGE in str(node):
            return node
        seen.add(id(node))
        node = node.__cause__ or node.__context__
    return None


def test_httpx_get_to_portal_is_refused() -> None:
    # The failure mode this guard exists for: a test whose stub misses the
    # code path sends a
    # real request. With the guard it must fail here, inside the suite,
    # before any bytes reach the portal.
    with pytest.raises((RuntimeError, httpx.HTTPError)) as excinfo:
        httpx.get("https://pro.guap.ru/inside/profile")
    guard = _guard_runtime_error(excinfo.value)
    assert guard is not None, f"no offline-guard error in the chain: {excinfo.value!r}"


def test_socket_connect_and_name_resolution_are_refused() -> None:
    # Nothing is sent: resolution is already refused for non-loopback
    # hosts, and raw connects are checked by address.
    with pytest.raises(RuntimeError, match=_GUARD_MESSAGE):
        socket.getaddrinfo("pro.guap.ru", 443)
    with pytest.raises(RuntimeError, match=_GUARD_MESSAGE):
        socket.create_connection(("pro.guap.ru", 443))
    with pytest.raises(RuntimeError, match=_GUARD_MESSAGE):
        socket.gethostbyname("pro.guap.ru")


def test_loopback_still_works() -> None:
    # socket.socketpair() is what the Windows event loop builds its
    # self-pipe on: the loopback connect behind it must pass the guard.
    left, right = socket.socketpair()
    try:
        left.sendall(b"ping")
        assert right.recv(4) == b"ping"
    finally:
        left.close()
        right.close()

    # asyncio.run of a coroutine that opens a loopback connection must
    # complete: the guard must not break the event loop the async tests
    # run on.

    async def echo(
        reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        data = await reader.readexactly(4)
        writer.write(data)
        await writer.drain()
        writer.close()
        await writer.wait_closed()

    async def roundtrip() -> bytes:
        server = await asyncio.start_server(echo, "127.0.0.1", 0)
        port = server.sockets[0].getsockname()[1]
        try:
            reader, writer = await asyncio.open_connection("127.0.0.1", port)
            writer.write(b"ping")
            await writer.drain()
            data = await reader.readexactly(4)
            writer.close()
            await writer.wait_closed()
            return data
        finally:
            server.close()
            await server.wait_closed()

    assert asyncio.run(roundtrip()) == b"ping"


def test_session_path_stays_in_tmp(tmp_path) -> None:
    # The fixture redirects GUAP_SESSION_PATH into the test's tmp dir:
    # the real ~/.guap-teacher-mcp/session.json is unreachable, and with
    # no file the stored cookie answers "no session" (load_cookie_string's
    # contract for a missing path).
    path = auth.session_path()
    assert path == tmp_path / "session.json"
    assert not path.exists()
    assert auth.load_cookie_string() is None
