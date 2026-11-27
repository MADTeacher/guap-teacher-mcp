"""Light path helpers shared by the CLI and the MCP server.

Standard library only: ``guap-teacher alerts`` and ``skills diff`` must stay
importable without pulling in the heavy MCP server module (a later task
switches server.py itself to these helpers).
"""

from __future__ import annotations

import os
from pathlib import Path

DEFAULT_DOWNLOAD_DIR_NAME = ".guap_mcp_tmp"


def default_download_dir() -> Path:
    """Download dir for report/material files (overridable via GUAP_DOWNLOAD_DIR).

    Defaults to '<cwd>/.guap_mcp_tmp': the MCP server is launched from the
    workspace (uv --directory <workspace> run), so student files stay inside
    the workspace instead of leaking to ~/Downloads.
    """
    env = os.environ.get("GUAP_DOWNLOAD_DIR")
    return Path(env) if env else Path.cwd() / DEFAULT_DOWNLOAD_DIR_NAME
