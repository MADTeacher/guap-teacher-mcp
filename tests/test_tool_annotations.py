"""Offline tests for the MCP tool annotations (F08).

MCP clients key safety prompts off the annotations: read_only_hint for
"safe to call", destructive_hint for "changes something". The write tools
must be distinguishable from reads at the protocol level, not only by a
docstring word.
"""

from __future__ import annotations

import pytest

from guap_teacher_mcp import server

WRITE_TOOLS = {
    "grade_report",
    "edit_task",
    "create_material",
    "edit_material",
    "create_notice",
}


@pytest.mark.asyncio
async def test_write_tools_are_annotated_not_read_only() -> None:
    tools = {tool.name: tool for tool in await server.mcp.list_tools()}
    assert len(tools) == 26  # every tool is listed exactly once
    # Nothing ships without annotations (SDK defaults would mark every
    # tool non-readonly and destructive).
    assert all(tool.annotations is not None for tool in tools.values())
    # Exactly the five write tools are destructive and not read-only.
    destructive = {
        name
        for name, tool in tools.items()
        if tool.annotations.read_only_hint is False
        and tool.annotations.destructive_hint is True
    }
    assert destructive == WRITE_TOOLS
    # authenticate changes local state (the session file) without
    # destroying anything: not read-only, but not destructive either.
    assert tools["authenticate"].annotations.destructive_hint is False
    assert tools["authenticate"].annotations.read_only_hint is False
    # Every other tool is announced as a pure read.
    for name, tool in tools.items():
        if name not in WRITE_TOOLS and name != "authenticate":
            assert tool.annotations.read_only_hint is True, name
