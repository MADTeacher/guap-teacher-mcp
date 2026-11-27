"""Runtime-behaviour tests for the MCP tools (F11/F12).

These tests pin how tools RUN, not what they return: a tool that never
awaits must be a plain function (the SDK runs it in a worker thread, so a
blocking request or pause cannot stop the event loop from reading its
input), portal access must be serialized by _portal_lock, and — once F12
lands — a lost session is judged by the page response itself, with one
shared client per process and no pre-flight /inside/profile request.
"""

from __future__ import annotations

import asyncio
import inspect
import threading
import time

import httpx
import pytest
import test_pages as fx
from mcp.server.mcpserver.exceptions import ToolError

from guap_teacher_mcp import common, tools_read, tools_session, tools_write

# --- F11: the event loop must keep breathing --------------------------------


def _tool_fn(name: str):
    """Resolve a tool function by name through the modules' TOOLS lists."""
    for fn, _annotations in [
        *tools_session.TOOLS,
        *tools_read.TOOLS,
        *tools_write.TOOLS,
    ]:
        if fn.__name__ == name:
            return fn
    raise AssertionError(f"no registered tool named {name!r}")


@pytest.mark.asyncio
async def test_only_awaiting_tools_are_coroutine_functions(mcp) -> None:
    # A coroutine function without `await` runs directly in the event loop,
    # so every blocking call inside stops the server from reading messages.
    # Only authenticate legitimately awaits (browser login); every other
    # tool must be a plain function (the SDK moves it to a worker thread).
    tools = await mcp.list_tools()
    assert tools
    for tool in tools:
        fn = inspect.unwrap(_tool_fn(tool.name))
        if not inspect.iscoroutinefunction(fn):
            continue  # plain function: the SDK runs it in a worker thread
        source = inspect.getsource(fn)
        assert "await" in source, (
            f"{tool.name} is a coroutine function but never awaits: "
            "it blocks the event loop"
        )


@pytest.mark.asyncio
async def test_tool_call_does_not_block_event_loop(call, portal) -> None:
    # While a tool waits on a slow portal response, a ticker task on the
    # event loop must keep waking up on schedule (max gap well below the
    # 0.5 s the fake portal sleeps).
    def slow_portal(params: object) -> httpx.Response:
        time.sleep(0.5)
        return httpx.Response(200, text=fx.REPORTS_HTML)

    portal.routes["/inside/professor/reports"] = slow_portal
    loop = asyncio.get_running_loop()
    gaps: list[float] = []
    done = asyncio.Event()

    async def ticker() -> None:
        last = loop.time()
        while not done.is_set():
            await asyncio.sleep(0.05)
            now = loop.time()
            gaps.append(now - last)
            last = now

    ticker_task = asyncio.create_task(ticker())
    await asyncio.sleep(0.15)  # the ticker is mid-sleep when the call starts
    try:
        result = await call("list_reports", semester="28")
    finally:
        done.set()
        await ticker_task
    assert result["count"] == 1  # the tool answer is intact
    assert gaps
    assert max(gaps) < 0.3  # the loop was never stuck for half a second


def test_portal_access_is_serialized(portal) -> None:
    # Two threads drive two tools at once: the fake detects overlapping
    # requests, and none may overlap (the «no parallel requests to the
    # portal» rule as code — _portal_lock).
    state = {"active": 0, "max_active": 0}

    def slow_portal(params: object) -> httpx.Response:
        state["active"] += 1
        state["max_active"] = max(state["max_active"], state["active"])
        time.sleep(0.2)
        state["active"] -= 1
        return httpx.Response(200, text=fx.TASKS_HTML)

    portal.routes["/inside/professor/reports"] = slow_portal
    portal.routes["/inside/professor/tasks"] = slow_portal
    start = threading.Barrier(2)
    failures: list[Exception] = []

    def worker(name: str, **arguments) -> None:
        start.wait()
        try:
            _tool_fn(name)(**arguments)
        except Exception as exc:  # noqa: BLE001 - reported via `failures`
            failures.append(exc)

    threads = [
        threading.Thread(target=worker, args=("list_reports",), kwargs={"semester": "28"}),
        threading.Thread(target=worker, args=("list_tasks",), kwargs={"semester": "28"}),
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    assert failures == []
    assert len(portal.calls) == 2  # both tools actually reached the fake
    assert state["max_active"] == 1  # never two requests at once


# --- F12: no pre-flight request, one client per process ---------------------


@pytest.mark.asyncio
async def test_tool_call_makes_no_preflight_request(call, portal) -> None:
    # The session is judged on the page response itself (F12): an ordinary
    # tool call must not spend a probe request on /inside/profile first.
    portal.routes["/inside/professor/reports"] = httpx.Response(
        200, text=fx.REPORTS_HTML
    )
    result = await call("list_reports", semester="28")
    assert result["count"] == 1  # the answer is intact
    assert portal.check_session_calls == 0  # no pre-flight probe
    assert [c["method"] for c in portal.calls] == ["GET"]  # one request total


@pytest.mark.asyncio
async def test_lost_session_on_response_reaches_the_model(call, portal) -> None:
    # A page answer that smells like a logged-out session — a redirect out
    # of the cabinet, or the SSO login form served as 200 — reaches the
    # model as ToolError naming authenticate (F10/F12), not as an
    # {"error": ...} payload that hides the fix.
    portal.routes["/inside/professor/tasks"] = httpx.Response(
        302, headers={"location": "https://sso.guap.ru/oauth2/auth"}
    )
    with pytest.raises(ToolError, match="authenticate"):
        await call("list_tasks")

    portal.routes["/inside/professor/tasks"] = httpx.Response(
        200, text='<html><body><form class="kc-form-login"></form></body></html>'
    )
    with pytest.raises(ToolError, match="authenticate"):
        await call("list_tasks")


@pytest.mark.asyncio
async def test_in_portal_redirect_is_not_session_loss(call, portal) -> None:
    # A redirect that stays inside the cabinet is data, not session loss:
    # get_page reports status/redirect and nothing raises.
    portal.routes["/inside/professor/tasks"] = httpx.Response(
        302, headers={"location": "/inside/professor/tasks?page=2"}
    )
    result = await call("get_page", path="/inside/professor/tasks")
    assert result["status"] == 302
    assert result["redirect"] == "/inside/professor/tasks?page=2"
    assert "text" not in result  # nothing was parsed from the redirect stub


def test_shared_client_is_reused_and_rebuilt_on_new_cookie(monkeypatch) -> None:
    # One GuapClient per process (F12): while the stored cookie string is
    # unchanged the shared client is reused; a new cookie closes the old
    # client and builds a fresh one. Every access runs under the lock.
    made: list[str] = []

    class CountingClient:
        def __init__(self, cookie: str) -> None:
            made.append(cookie)

        def close(self) -> None:
            pass

    cookies = iter(["PHPSESSID=first", "PHPSESSID=first", "PHPSESSID=second"])
    monkeypatch.setattr(common, "load_cookie_string", lambda: next(cookies))
    monkeypatch.setattr(common, "GuapClient", CountingClient)
    monkeypatch.setattr(common, "_shared_client_obj", None)
    monkeypatch.setattr(common, "_shared_client_cookie", None)
    try:
        with common._portal_lock:
            first = common._shared_client()
            second = common._shared_client()  # same cookie: reused
            assert first is second
            assert made == ["PHPSESSID=first"]
            third = common._shared_client()  # new cookie: rebuilt
    finally:
        # Never leak a stub client into other tests.
        common._shared_client_obj = None
        common._shared_client_cookie = None
    assert third is not second
    assert made == ["PHPSESSID=first", "PHPSESSID=second"]
