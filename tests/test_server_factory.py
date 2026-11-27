"""Offline tests for the create_server() factory.

Importing guap_teacher_mcp.server must build nothing (no module-level
MCPServer, no home-directory reads) — the server exists only inside
create_server(). The registry test pins the 26 tools with their
annotations against a stored literal, so a silent registration change
(a lost tool, a flipped hint) cannot pass.
"""

from __future__ import annotations

import importlib

import pytest
from mcp.types import ToolAnnotations

from guap_teacher_mcp import server

# The stored literal of the 26 tools: (name, annotations) pairs, exactly
# the READ/WRITE/AUTH values of common.py.
_READ = ToolAnnotations(read_only_hint=True, open_world_hint=False)
_WRITE = ToolAnnotations(
    read_only_hint=False,
    destructive_hint=True,
    idempotent_hint=False,
    open_world_hint=False,
)
_AUTH = ToolAnnotations(
    read_only_hint=False,
    destructive_hint=False,
    idempotent_hint=True,
    open_world_hint=True,
)

EXPECTED_TOOLS = sorted(
    [
        ("authenticate", _AUTH),
        ("check_auth_status", _READ),
        ("list_my_pages", _READ),
        ("discover_teacher_routes", _READ),
        ("get_page", _READ),
        ("list_reports", _READ),
        ("get_report", _READ),
        ("download_report", _READ),
        ("grade_report", _WRITE),
        ("edit_task", _WRITE),
        ("create_material", _WRITE),
        ("edit_material", _WRITE),
        ("create_notice", _WRITE),
        ("list_tasks", _READ),
        ("get_task", _READ),
        ("list_subjects", _READ),
        ("get_subject", _READ),
        ("get_group_grades", _READ),
        ("get_group_info", _READ),
        ("get_student", _READ),
        ("list_materials", _READ),
        ("list_notices", _READ),
        ("get_notice", _READ),
        ("download_url", _READ),
        ("list_security_alerts", _READ),
        ("get_schedule", _READ),
    ],
    key=lambda pair: pair[0],
)


def test_importing_server_builds_nothing() -> None:
    # The module-level `mcp = MCPServer(...)` (plus the skill://
    # registration it triggers) must not exist — importing the module
    # creates no server and reads nothing from the home directory.
    module = importlib.reload(server)
    assert not hasattr(module, "mcp")


@pytest.mark.asyncio
async def test_tool_registry_is_stable() -> None:
    # A fresh create_server() registers exactly the 26 tools,
    # each with its annotation — no more, no less.
    tools = await server.create_server().list_tools()
    pairs = sorted((tool.name, tool.annotations) for tool in tools)
    assert pairs == EXPECTED_TOOLS


def test_main_builds_the_server_once_and_runs_it(monkeypatch) -> None:
    # main() is the console-script entry point: it builds one server via
    # create_server() and runs exactly that object.
    calls: list[object] = []

    class RecordingServer:
        def run(self) -> None:
            calls.append(self)

    server_obj = RecordingServer()
    monkeypatch.setattr(server, "create_server", lambda: server_obj)
    server.main()
    assert calls == [server_obj]  # built once, and that object was run
