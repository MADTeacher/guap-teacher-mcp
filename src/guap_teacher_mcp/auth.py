"""Playwright-based authentication for pro.guap.ru.

Opens a browser, the teacher logs in through GUAP SSO (Keycloak) manually,
and only the portal's own cookies are stored for reuse by the HTTP client,
in an owner-only file. No credentials are ever handled by this code.
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import json
import os
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

GUAP_URL = "https://pro.guap.ru"
# Any /inside/* page redirects to the SSO login when not authenticated,
# so it doubles as a convenient login entry point.
LOGIN_ENTRY_URL = f"{GUAP_URL}/inside/profile"

DEFAULT_SESSION_DIR = Path.home() / ".guap-teacher-mcp"

# Domains the portal actually receives cookies for. SSO cookies of
# sso.guap.ru are never sent to pro.guap.ru and this code never talks to
# SSO itself (a lost session means a new browser login).
PORTAL_COOKIE_DOMAINS = ("pro.guap.ru", ".guap.ru")


def session_path() -> Path:
    """Session cookie file location (overridable via GUAP_SESSION_PATH)."""
    env = os.environ.get("GUAP_SESSION_PATH")
    return Path(env) if env else DEFAULT_SESSION_DIR / "session.json"


def load_cookie_string(path: Optional[Path] = None) -> Optional[str]:
    """Return stored cookies as a 'name=value; ...' header, or None."""
    path = path or session_path()
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    cookies = [
        c for c in data.get("cookies", [])
        if c.get("domain") in PORTAL_COOKIE_DOMAINS
    ]
    if not cookies:
        return None
    return "; ".join(f"{c['name']}={c['value']}" for c in cookies)


def save_session_cookies(save_path: Path, cookies: list[dict]) -> int:
    """Store portal cookies in an owner-only JSON file.

    Keeps only cookies whose domain is exactly in PORTAL_COOKIE_DOMAINS.
    When nothing is kept, returns 0 without touching the filesystem: an
    existing session file stays as is and no new file is created.
    The parent directory is created with mode 0o700 and the file is written
    through os.open with mode 0o600, so a freshly created file is readable
    by its owner only; os.chmod afterwards tightens a pre-existing file
    where the platform allows it. Returns the number of cookies kept.
    """
    kept = [c for c in cookies if c.get("domain") in PORTAL_COOKIE_DOMAINS]
    if not kept:
        return 0
    save_path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    payload = {
        "saved_at": datetime.now(timezone.utc).isoformat(),
        "cookies": kept,
    }
    fd = os.open(save_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, ensure_ascii=False, indent=2)
    try:
        os.chmod(save_path, 0o600)
    except OSError:
        pass
    return len(kept)


def _probe_chromium_sync() -> bool:
    """Try launching Chromium in a private event loop (safe in any thread)."""
    from playwright.async_api import async_playwright

    try:
        asyncio.run(_try_launch(async_playwright))
        return True
    except Exception:
        return False


def _ensure_playwright_browsers() -> bool:
    """Check that Chromium is available; install it on demand.

    Runs the probe in a worker thread: this function may be called from a
    running event loop (the MCP server context), where asyncio.run() is
    forbidden and would silently orphan the coroutine.
    """
    try:
        from playwright.async_api import async_playwright  # noqa: F401
    except ImportError:
        return False

    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
        if pool.submit(_probe_chromium_sync).result():
            return True

    # Never stdout: inside the stdio MCP server it is the JSON-RPC channel.
    print(
        "Installing Playwright Chromium (this may take 1-2 minutes)...",
        file=sys.stderr,
    )
    try:
        result = subprocess.run(
            [sys.executable, "-m", "playwright", "install", "chromium"],
            capture_output=True,
            text=True,
            timeout=600,
        )
        if result.returncode == 0:
            print("Playwright Chromium installed.", file=sys.stderr)
            return True
        print(f"playwright install failed: {result.stderr}", file=sys.stderr)
        return False
    except Exception as exc:  # pragma: no cover - environment-dependent
        print(f"playwright install error: {exc}", file=sys.stderr)
        return False


async def _try_launch(async_playwright: Any) -> None:
    async with async_playwright() as p:
        browser = await p.chromium.launch()
        await browser.close()


async def authenticate_with_browser(
    save_path: Optional[Path] = None,
    timeout_s: int = 180,
    headless: bool = False,
) -> dict[str, Any]:
    """Log in via a real browser and persist session cookies.

    The browser opens pro.guap.ru and redirects to the GUAP SSO login form.
    The user enters their credentials manually (headless=False recommended);
    once the browser lands back on an /inside/* page, cookies are collected.

    Returns a dict with 'success' and either 'cookie_count'/'save_path'
    or 'error'.
    """
    from playwright.async_api import async_playwright

    save_path = save_path or session_path()

    if not _ensure_playwright_browsers():
        return {"success": False, "error": "Playwright Chromium is not available"}

    try:
        async with async_playwright() as p:
            browser = await p.chromium.launch(headless=headless)
            context = await browser.new_context()
            page = await context.new_page()

            await page.goto(LOGIN_ENTRY_URL, wait_until="domcontentloaded")
            # Wait until the user completes SSO and returns to the cabinet.
            await page.wait_for_url(
                f"{GUAP_URL}/inside/**", timeout=timeout_s * 1000
            )
            # Give the server a moment to set the final session cookies.
            await page.wait_for_load_state("networkidle", timeout=30_000)

            cookies = await context.cookies()
            await browser.close()
    except Exception as exc:
        return {"success": False, "error": f"Login did not complete: {exc}"}

    kept_count = save_session_cookies(save_path, cookies)
    if not kept_count:
        return {"success": False, "error": "No portal cookies captured"}

    return {
        "success": True,
        "cookie_count": kept_count,
        "save_path": str(save_path),
    }
