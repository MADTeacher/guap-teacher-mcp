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


def _install_fake_api(monkeypatch, playwright_cls):
    """Serve `playwright.async_api.async_playwright` from a fake class."""
    fake_api = types.ModuleType("playwright.async_api")
    fake_api.async_playwright = lambda: playwright_cls()
    fake_pkg = types.ModuleType("playwright")
    fake_pkg.async_api = fake_api
    monkeypatch.setitem(sys.modules, "playwright", fake_pkg)
    monkeypatch.setitem(sys.modules, "playwright.async_api", fake_api)


def _install_fake_playwright(monkeypatch):
    _install_fake_api(monkeypatch, _FakePlaywright)


def test_authenticate_with_browser_saves_portal_cookies_only(tmp_path, monkeypatch):
    _install_fake_playwright(monkeypatch)
    monkeypatch.setattr(auth, "_ensure_playwright_browsers", lambda: True)
    save_path = tmp_path / "nested" / "session.json"

    result = asyncio.run(auth.authenticate_with_browser(save_path=save_path))

    assert result["success"] is True
    assert result["cookie_count"] == 2
    data = json.loads(save_path.read_text(encoding="utf-8"))
    assert [c["domain"] for c in data["cookies"]] == ["pro.guap.ru", ".guap.ru"]


# --- load_cookie_string failure modes ----------------------------------------


def test_load_cookie_string_answers_none_for_a_corrupt_file(tmp_path):
    path = tmp_path / "session.json"
    path.write_text("{not json", encoding="utf-8")
    assert auth.load_cookie_string(path) is None


def test_load_cookie_string_answers_none_for_an_unreadable_file(tmp_path):
    # A directory at the session path "exists", so read_text raises
    # OSError -> None instead of a traceback.
    assert auth.load_cookie_string(tmp_path) is None


def test_load_cookie_string_answers_none_without_portal_cookies(tmp_path):
    path = tmp_path / "session.json"
    data = {
        "saved_at": "2026-01-01T00:00:00+00:00",
        "cookies": [{"name": "sso", "value": "3", "domain": "sso.guap.ru"}],
    }
    path.write_text(json.dumps(data), encoding="utf-8")
    assert auth.load_cookie_string(path) is None


# --- save_session_cookies: a chmod failure keeps the count -------------------


def test_save_session_cookies_returns_count_when_chmod_fails(tmp_path, monkeypatch):
    def refuse(path, mode):
        raise OSError("chmod is not supported here")

    monkeypatch.setattr(os, "chmod", refuse)
    save_path = tmp_path / "session.json"
    kept = auth.save_session_cookies(
        save_path, [{"name": "portal", "value": "1", "domain": "pro.guap.ru"}]
    )
    assert kept == 1
    data = json.loads(save_path.read_text(encoding="utf-8"))
    assert [c["name"] for c in data["cookies"]] == ["portal"]


# --- the Chromium probe -------------------------------------------------------


def test_probe_chromium_sync_true_when_launch_succeeds(monkeypatch):
    _install_fake_api(monkeypatch, _FakePlaywright)
    assert auth._probe_chromium_sync() is True


def test_probe_chromium_sync_false_when_launch_fails(monkeypatch):
    class FailingPlaywright(_FakePlaywright):
        async def launch(self, **kw):
            raise RuntimeError("no chromium on this machine")

    _install_fake_api(monkeypatch, FailingPlaywright)
    assert auth._probe_chromium_sync() is False


def test_ensure_playwright_browsers_false_when_playwright_missing(
    monkeypatch, capsys
):
    # None in sys.modules makes `from playwright.async_api import ...`
    # raise ImportError: the answer is False, no install is attempted and
    # stdout stays clean (it is the stdio JSON-RPC channel).
    monkeypatch.setitem(sys.modules, "playwright", None)
    monkeypatch.setitem(sys.modules, "playwright.async_api", None)
    assert auth._ensure_playwright_browsers() is False
    captured = capsys.readouterr()
    assert captured.out == ""


def test_try_launch_opens_and_closes_the_browser():
    launched: list[bool] = []
    closed: list[bool] = []

    class RecordingBrowser(_FakeBrowser):
        async def close(self):
            closed.append(True)

    class RecordingPlaywright(_FakePlaywright):
        async def launch(self, **kw):
            launched.append(True)
            return RecordingBrowser()

    asyncio.run(auth._try_launch(lambda: RecordingPlaywright()))
    assert launched == [True]
    assert closed == [True]


# --- authenticate_with_browser error dicts ------------------------------------


def test_authenticate_answers_error_when_chromium_unavailable(tmp_path, monkeypatch):
    monkeypatch.setattr(auth, "_ensure_playwright_browsers", lambda: False)
    save_path = tmp_path / "session.json"
    result = asyncio.run(auth.authenticate_with_browser(save_path=save_path))
    assert result == {
        "success": False,
        "error": "Playwright Chromium is not available",
    }
    assert not save_path.exists()  # nothing is saved


def test_authenticate_answers_error_when_browser_session_fails(
    tmp_path, monkeypatch
):
    class ExplodingPage(_FakePage):
        async def goto(self, url, **kw):
            raise TimeoutError("SSO never came back")

    class ExplodingContext(_FakeContext):
        async def new_page(self):
            return ExplodingPage()

    class ExplodingBrowser(_FakeBrowser):
        async def new_context(self):
            return ExplodingContext()

    class ExplodingPlaywright(_FakePlaywright):
        async def launch(self, **kw):
            return ExplodingBrowser()

    _install_fake_api(monkeypatch, ExplodingPlaywright)
    monkeypatch.setattr(auth, "_ensure_playwright_browsers", lambda: True)
    save_path = tmp_path / "session.json"
    result = asyncio.run(auth.authenticate_with_browser(save_path=save_path))
    assert result["success"] is False
    assert result["error"].startswith("Login did not complete: ")
    assert "SSO never came back" in result["error"]
    assert not save_path.exists()  # nothing is saved


def test_authenticate_answers_error_when_no_portal_cookies_captured(
    tmp_path, monkeypatch
):
    class ForeignOnlyContext(_FakeContext):
        async def cookies(self):
            return [
                {"name": "sso", "value": "c", "domain": "sso.guap.ru"},
                {"name": "counter", "value": "d", "domain": "mail.ru"},
            ]

    class ForeignOnlyBrowser(_FakeBrowser):
        async def new_context(self):
            return ForeignOnlyContext()

    class ForeignOnlyPlaywright(_FakePlaywright):
        async def launch(self, **kw):
            return ForeignOnlyBrowser()

    _install_fake_api(monkeypatch, ForeignOnlyPlaywright)
    monkeypatch.setattr(auth, "_ensure_playwright_browsers", lambda: True)
    save_path = tmp_path / "session.json"
    result = asyncio.run(auth.authenticate_with_browser(save_path=save_path))
    assert result == {"success": False, "error": "No portal cookies captured"}
    assert not save_path.exists()  # nothing is saved
