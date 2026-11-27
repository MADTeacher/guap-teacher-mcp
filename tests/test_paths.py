"""Offline tests for the light path helpers (no heavy imports)."""

from pathlib import Path

from guap_teacher_mcp import common, paths


def test_env_override_wins(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("GUAP_DOWNLOAD_DIR", str(tmp_path / "custom"))
    assert paths.default_download_dir() == tmp_path / "custom"


def test_default_is_cwd_dot_guap_mcp_tmp(tmp_path, monkeypatch) -> None:
    monkeypatch.delenv("GUAP_DOWNLOAD_DIR", raising=False)
    monkeypatch.chdir(tmp_path)
    assert paths.default_download_dir() == Path.cwd() / ".guap_mcp_tmp"


def test_server_uses_the_light_paths_module() -> None:
    # The download dir is defined once in the package: common.py imports
    # the helper from paths and keeps no own copy of it or of the literal.
    assert common.default_download_dir is paths.default_download_dir
    assert not hasattr(common, "DEFAULT_DOWNLOAD_DIR_NAME")
