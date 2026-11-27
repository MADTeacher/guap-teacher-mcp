"""GUAP teacher MCP server (stdio).

This module only assembles the server: create_server() builds an
MCPServer("guap-teacher"), registers the tool functions of the tools_*
modules with their annotations, and exposes repository skills
(skills/<name>/SKILL.md) as read-only skill:// resources (Skills over
MCP). The tools themselves are plain functions in tools_session.py /
tools_read.py / tools_write.py; the plumbing they share lives in
common.py.

Importing this module creates no server and reads nothing from the home
directory — the server exists only inside create_server() (F20).
"""

from __future__ import annotations

from mcp.server.mcpserver import MCPServer

from . import skills, tools_read, tools_session, tools_write


def create_server() -> MCPServer:
    """Build the MCP server: the 26 tools with their annotations and the
    skill:// resources. Import-time side effect in previous versions,
    factory since F20 — call it again for a second instance in-process."""
    mcp = MCPServer("guap-teacher")
    for tool_fn, tool_annotations in [
        *tools_session.TOOLS,
        *tools_read.TOOLS,
        *tools_write.TOOLS,
    ]:
        mcp.add_tool(tool_fn, annotations=tool_annotations)
    # Expose skills as skill:// resources — Skills over MCP. Canonical
    # names (packaged data, or <repo>/skills in a checkout) with personal
    # overrides from ~/.agents/skills (GUAP_SKILLS_DIR).
    skills.register_skill_resources(
        mcp, skills.canonical_skills_root(), skills.personal_skills_root()
    )
    return mcp


def main() -> None:
    """Entry point for the `guap-teacher` console script (stdio transport)."""
    create_server().run()


if __name__ == "__main__":
    main()
