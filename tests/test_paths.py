"""Offline tests for the light path helpers (no heavy imports)."""

from pathlib import Path

from guap_teacher_mcp import paths, server


def test_env_override_wins(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("GUAP_DOWNLOAD_DIR", str(tmp_path / "custom"))
    assert paths.default_download_dir() == tmp_path / "custom"


def test_default_is_cwd_dot_guap_mcp_tmp(tmp_path, monkeypatch) -> None:
    monkeypatch.delenv("GUAP_DOWNLOAD_DIR", raising=False)
    monkeypatch.chdir(tmp_path)
    assert paths.default_download_dir() == Path.cwd() / ".guap_mcp_tmp"


def test_server_literal_matches_paths_until_the_copy_is_removed() -> None:
    # server.py keeps its own literal until a later task switches it to paths.
    assert server.DEFAULT_DOWNLOAD_DIR_NAME == paths.DEFAULT_DOWNLOAD_DIR_NAME
