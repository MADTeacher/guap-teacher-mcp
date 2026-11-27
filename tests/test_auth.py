"""Offline tests for auth.py browser bootstrap (no network, no browser).

The install-on-demand path may run inside the stdio MCP server, where
stdout is the JSON-RPC channel: every message must go to stderr only.
Session files are always written to explicit tmp_path locations: the real
~/.guap-teacher-mcp/session.json is a secret and is never read here.
"""

import asyncio
import json
import os
import stat
import sys
import types

from guap_teacher_mcp import auth


def _fake_subprocess(returncode=0, stderr=""):
    return types.SimpleNamespace(run=lambda cmd, **kw: types.SimpleNamespace(
        returncode=returncode, stderr=stderr
    ))


def _sample_cookies():
    return [
        {"name": "portal_a", "value": "a", "domain": "pro.guap.ru"},
        {"name": "shared_b", "value": "b", "domain": ".guap.ru"},
        {"name": "sso_c", "value": "c", "domain": "sso.guap.ru"},
        {"name": "counter_d", "value": "d", "domain": "yandex.ru"},
        {"name": "counter_e", "value": "e", "domain": "mail.ru"},
    ]


def test_probe_ok_no_output(monkeypatch, capsys):
    monkeypatch.setattr(auth, "_probe_chromium_sync", lambda: True)
    assert auth._ensure_playwright_browsers() is True
    captured = capsys.readouterr()
    assert captured.out == ""  # stdout is the stdio JSON-RPC channel
    assert captured.err == ""


def test_install_on_demand_writes_to_stderr_only(monkeypatch, capsys):
    monkeypatch.setattr(auth, "_probe_chromium_sync", lambda: False)
    monkeypatch.setattr(auth, "subprocess", _fake_subprocess(returncode=0))
    assert auth._ensure_playwright_browsers() is True
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "Installing Playwright Chromium" in captured.err
    assert "installed" in captured.err


def test_install_failure_reports_to_stderr(monkeypatch, capsys):
    monkeypatch.setattr(auth, "_probe_chromium_sync", lambda: False)
    monkeypatch.setattr(auth, "subprocess", _fake_subprocess(returncode=1, stderr="boom"))
    assert auth._ensure_playwright_browsers() is False
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "boom" in captured.err


def test_save_session_cookies_keeps_only_portal_cookies(tmp_path):
    save_path = tmp_path / "session.json"
    kept = auth.save_session_cookies(save_path, _sample_cookies())
    assert kept == 2
    data = json.loads(save_path.read_text(encoding="utf-8"))
    assert "saved_at" in data
    assert [c["domain"] for c in data["cookies"]] == ["pro.guap.ru", ".guap.ru"]


def test_save_session_cookies_opens_file_with_owner_only_mode(tmp_path, monkeypatch):
    save_path = tmp_path / "subdir" / "session.json"
    recorded = {}
    real_open = os.open

    def fake_open(path, flags, mode=0o666, *args, **kwargs):
        recorded["mode"] = mode
        return real_open(path, flags, mode, *args, **kwargs)

    monkeypatch.setattr(os, "open", fake_open)
    kept = auth.save_session_cookies(
        save_path, [{"name": "c", "value": "v", "domain": ".guap.ru"}]
    )
    assert kept == 1
    assert save_path.parent.exists()
    assert recorded["mode"] == 0o600
    if sys.platform != "win32":
        assert stat.S_IMODE(save_path.stat().st_mode) == 0o600


def test_save_session_cookies_keeps_existing_file_when_nothing_to_keep(tmp_path):
    # (a) a pre-existing file stays byte-identical when no cookie survives
    # the domain filter...
    save_path = tmp_path / "session.json"
    original = json.dumps(
        {
            "saved_at": "2026-01-01T00:00:00+00:00",
            "cookies": [{"name": "portal", "value": "1", "domain": "pro.guap.ru"}],
        },
        ensure_ascii=False,
        indent=2,
    )
    save_path.write_text(original, encoding="utf-8")

    foreign = [
        {"name": "sso_c", "value": "c", "domain": "sso.guap.ru"},
        {"name": "counter_d", "value": "d", "domain": "yandex.ru"},
    ]
    assert auth.save_session_cookies(save_path, foreign) == 0
    assert save_path.read_text(encoding="utf-8") == original

    # (b) ... and when the file does not exist it is not created.
    fresh_path = tmp_path / "fresh" / "session.json"
    assert auth.save_session_cookies(fresh_path, foreign) == 0
    assert not fresh_path.exists()


def test_load_cookie_string_ignores_foreign_and_lookalike_domains(tmp_path):
    path = tmp_path / "session.json"
    data = {
        "saved_at": "2026-01-01T00:00:00+00:00",
        "cookies": [
            {"name": "portal", "value": "1", "domain": "pro.guap.ru"},
            {"name": "shared", "value": "2", "domain": ".guap.ru"},
            {"name": "sso", "value": "3", "domain": "sso.guap.ru"},
            {"name": "notg", "value": "4", "domain": "notguap.ru"},
            {"name": "evil", "value": "5", "domain": "pro.guap.ru.evil.example"},
        ],
    }
    path.write_text(json.dumps(data), encoding="utf-8")
    assert auth.load_cookie_string(path) == "portal=1; shared=2"


class _FakePage:
    async def goto(self, url, **kw):
        pass

    async def wait_for_url(self, url, **kw):
        pass

    async def wait_for_load_state(self, state, **kw):
        pass


class _FakeContext:
    async def new_page(self):
        return _FakePage()

    async def cookies(self):
        return _sample_cookies()


class _FakeBrowser:
    async def new_context(self):
        return _FakeContext()

    async def close(self):
        pass


class _FakePlaywright:
    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    @property
    def chromium(self):
        return self

    async def launch(self, **kw):
        return _FakeBrowser()


def _install_fake_playwright(monkeypatch):
    fake_api = types.ModuleType("playwright.async_api")
    fake_api.async_playwright = lambda: _FakePlaywright()
    fake_pkg = types.ModuleType("playwright")
    fake_pkg.async_api = fake_api
    monkeypatch.setitem(sys.modules, "playwright", fake_pkg)
    monkeypatch.setitem(sys.modules, "playwright.async_api", fake_api)


def test_authenticate_with_browser_saves_portal_cookies_only(tmp_path, monkeypatch):
    _install_fake_playwright(monkeypatch)
    monkeypatch.setattr(auth, "_ensure_playwright_browsers", lambda: True)
    save_path = tmp_path / "nested" / "session.json"

    result = asyncio.run(auth.authenticate_with_browser(save_path=save_path))

    assert result["success"] is True
    assert result["cookie_count"] == 2
    data = json.loads(save_path.read_text(encoding="utf-8"))
    assert [c["domain"] for c in data["cookies"]] == ["pro.guap.ru", ".guap.ru"]
