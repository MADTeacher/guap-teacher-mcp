"""Version single-sourcing: __init__.py is the one source of the version."""

import json
import tomllib
from pathlib import Path

import guap_teacher_mcp

ROOT = Path(__file__).resolve().parents[1]


def test_manifests_match_package_version():
    plugin = json.loads(
        (ROOT / "guap-teacher" / ".zcode-plugin" / "plugin.json").read_text(
            encoding="utf-8"
        )
    )
    marketplace = json.loads(
        (ROOT / "marketplace.json").read_text(encoding="utf-8")
    )
    assert plugin["version"] == guap_teacher_mcp.__version__
    assert marketplace["plugins"][0]["version"] == guap_teacher_mcp.__version__


def test_package_version_is_single_sourced():
    data = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    assert "version" not in data["project"]
    assert data["project"]["dynamic"] == ["version"]
