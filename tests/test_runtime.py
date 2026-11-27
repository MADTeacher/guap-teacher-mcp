"""Runtime-behaviour tests for server.py tools (F11/F12).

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
import json
import threading
import time

import httpx
import pytest
import test_pages as fx
from fake_portal import FakeClient
from guap_teacher_mcp import server
from mcp.server.mcpserver.exceptions import ToolError


# --- F11: the event loop must keep breathing --------------------------------


@pytest.mark.asyncio
async def test_only_awaiting_tools_are_coroutine_functions() -> None:
    # A coroutine function without `await` runs directly in the event loop,
    # so every blocking call inside stops the server from reading messages.
    # Only authenticate legitimately awaits (browser login); every other
    # tool must be a plain function (the SDK moves it to a worker thread).
    tools = await server.mcp.list_tools()
    assert tools
    for tool in tools:
        fn = inspect.unwrap(getattr(server, tool.name))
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
            getattr(server, name)(**arguments)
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
