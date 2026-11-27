"""Shared fixtures for the offline tool-layer tests.

`portal` swaps the client factories of server.py for a FakeClient so tools
run against canned responses (no network); `call` drives tools through
server.mcp.call_tool, exercising tool registration and argument schemas.
"""

from __future__ import annotations

import json
from typing import Any

import pytest

from fake_portal import FakeClient
from guap_teacher_mcp import server


@pytest.fixture
def portal(tmp_path, monkeypatch) -> FakeClient:
    """A FakeClient wired into server.py in place of the real GuapClient.

    Only the client factory (_get_client) is swapped: the real
    _authed_client stays in place, so its session pre-flight and the
    _portal_lock serialization (F11) cover every tool call the same way
    they do in production. Downloads (GUAP_DOWNLOAD_DIR) are redirected
    to tmp_path/"downloads" so nothing lands in the workspace during tests.
    """
    fake = FakeClient()
    monkeypatch.setattr(server, "_get_client", lambda: fake)
    monkeypatch.setenv("GUAP_DOWNLOAD_DIR", str(tmp_path / "downloads"))
    return fake


@pytest.fixture
def call():
    """Sync handle on the async MCP dispatch: await call(name, **arguments).

    Returns the parsed JSON payload of the tool (content[0].text); SDK
    errors (unknown tool, bad arguments) and tool crashes propagate as
    exceptions from server.mcp.call_tool.
    """

    async def _call(name: str, /, **arguments: Any) -> object:
        result = await server.mcp.call_tool(name, arguments)
        return json.loads(result.content[0].text)

    return _call
