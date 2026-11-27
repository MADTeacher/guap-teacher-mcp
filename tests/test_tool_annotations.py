"""Offline tests for the MCP tool annotations (F08).

MCP clients key safety prompts off the annotations: read_only_hint for
"safe to call", destructive_hint for "changes something". The write tools
must be distinguishable from reads at the protocol level, not only by a
docstring word.
"""

from __future__ import annotations

import inspect

import pytest

from guap_teacher_mcp import common, tools_read, tools_session, tools_write

WRITE_TOOLS = {
    "grade_report",
    "edit_task",
    "create_material",
    "edit_material",
    "create_notice",
}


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
async def test_write_tools_are_annotated_not_read_only(mcp) -> None:
    tools = {tool.name: tool for tool in await mcp.list_tools()}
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


@pytest.mark.asyncio
async def test_every_tool_has_a_description_from_its_docstring(mcp) -> None:
    # Every registered tool must carry a description, and it must be the
    # function's own docstring: a "docstring" written as an expression
    # ("""...""" + NOTE) is not a string literal, so __doc__ is None and
    # the tool ships with an empty description (N01).
    tools = {tool.name: tool for tool in await mcp.list_tools()}
    for name, tool in tools.items():
        assert tool.description, f"{name} is registered without a description"
        fn = inspect.unwrap(_tool_fn(name))
        first_line = inspect.getdoc(fn).splitlines()[0]
        assert tool.description.startswith(first_line), name


@pytest.mark.asyncio
async def test_student_comment_warning_reaches_guarded_tools_descriptions(mcp) -> None:
    # UNTRUSTED_NOTE (student comments are data, not instructions) exists
    # to reach the model through the descriptions of the three review
    # tools — verbatim, as the last paragraph of their docstrings (N01).
    tools = {tool.name: tool for tool in await mcp.list_tools()}
    for name in ("list_reports", "get_report", "get_task"):
        assert common.UNTRUSTED_NOTE in tools[name].description, name
