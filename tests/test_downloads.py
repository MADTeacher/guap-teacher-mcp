"""Offline tests for the download tools (F03): the file name a response
provides — from Content-Disposition or from the URL — must never move the
saved file outside the target directory.

Pure helper tests go through common._safe_target; the tool-level tests
drive download_report/download_url via the `call` fixture with a FakeClient
(no network). The foreign hosts below are attack examples that must be
refused or stripped, never contacted.
"""

from __future__ import annotations

import re
from pathlib import Path

import httpx
import pytest

from guap_teacher_mcp import common

# The reserved Windows device names must be neutralized as plain files.
BIDI_CONTROLS = re.compile(r"[\u202a-\u202e\u2066-\u2069]")


def _saved_bytes(result: dict) -> bytes:
    """Read the downloaded file (plain helper: pathlib reads stay out of async tests)."""
    return Path(result["saved_to"]).read_bytes()


def _saved_path(result: dict) -> Path:
    """Resolve the saved file path (plain helper: pathlib stays out of async tests)."""
    return Path(result["saved_to"]).resolve()


@pytest.mark.parametrize(
    "raw_name",
    [
        "../../escaped.txt",
        "..\\..\\escaped.txt",
        "%2e%2e%2f%2e%2e%2fescaped.txt",
        "C:\\temp\\evil.txt",
        "/etc/passwd",
        "CON",
        "con.txt",
        "LPT1.docx",
        "a/b/c.txt",
        "..",
        ".",
        "",
        "trailing_dots...",
        "trailing space ",
        "colon:name",
        "nul\x00byte",
        "download?w=1",
        "https://evil.example/x.txt",
        "re\u202etset.txt",
        "CONIN$.log",
        "LPT\u00b2.docx",
    ],
)
def test_safe_target(tmp_path, raw_name: str) -> None:
    out_dir = tmp_path / "out"
    target = common._safe_target(out_dir, raw_name)
    assert target.is_relative_to(out_dir.resolve())  # stays inside out_dir
    assert target.parent == out_dir.resolve()  # a plain file name, no path
    assert target.name  # never empty
    assert not set('<>:"|?*\x00') & set(target.name)
    assert "/" not in target.name and "\\" not in target.name
    assert not BIDI_CONTROLS.search(target.name)


@pytest.mark.asyncio
async def test_download_report_stays_inside_target_dir(
    call, portal, tmp_path
) -> None:
    portal.routes["/inside/professor/reports/900001/download"] = httpx.Response(
        200,
        content=b"x",
        headers={"content-disposition": 'attachment; filename="../../escaped.txt"'},
    )
    out = tmp_path / "out"
    result = await call("download_report", report_id=900001, save_dir=str(out))
    assert "error" not in result
    saved = _saved_path(result)
    assert saved.is_relative_to(out.resolve())  # nothing escapes the target dir
    assert not (out.parent / "escaped.txt").exists()
    assert _saved_bytes(result) == b"x"


@pytest.mark.asyncio
async def test_download_url_fallback_name_drops_query(
    call, portal, tmp_path
) -> None:
    # No Content-Disposition header: the fallback name is the last path
    # segment without the query string (Windows refuses to write "download?w=1").
    url = "/inside/professor/materials/download?w=1"
    portal.routes[url] = httpx.Response(200, content=b"payload")
    out = tmp_path / "out"
    result = await call("download_url", url=url, save_dir=str(out))
    assert "error" not in result
    saved = Path(result["saved_to"])
    assert saved.parent == out.resolve()
    assert saved.name == "download"
    assert _saved_bytes(result) == b"payload"


@pytest.mark.asyncio
async def test_download_url_rejects_foreign_host(call, portal) -> None:
    # "pro.guap.ru" as a substring is not a host check: all three forms
    # below are attacks (evil hosts) and must be refused before any GET.
    foreign_urls = [
        "https://pro.guap.ru.evil.example/x",
        "https://evil.example/pro.guap.ru/x",
        "https://evil.example/?next=https://pro.guap.ru",
    ]
    for url in foreign_urls:
        result = await call("download_url", url=url)
        assert "error" in result, url
        assert portal.calls == []  # no request to the evil host


@pytest.mark.asyncio
async def test_download_url_accepts_portal_urls(call, portal) -> None:
    cases = {
        "/inside/professor/materials/download": b"a",
        "https://pro.guap.ru/inside/professor/materials/download": b"b",
        "https://PRO.GUAP.RU/x": b"c",  # host comparison is case-insensitive
    }
    portal.routes.update(
        {url: httpx.Response(200, content=payload) for url, payload in cases.items()}
    )
    for url, payload in cases.items():
        result = await call("download_url", url=url)
        assert "error" not in result, url
        assert _saved_bytes(result) == payload
