"""Offline tests for the download tools: the file name a response
provides — from Content-Disposition or from the URL — must never move the
saved file outside the target directory, and must never replace a file
that is already there.

Pure helper tests go through common._safe_target; the tool-level tests
drive download_report/download_url via the `call` fixture with a FakeClient
(no network). The foreign hosts below are attack examples that must be
refused or stripped, never contacted.
"""

from __future__ import annotations

import os
import re
import sys
from pathlib import Path

import httpx
import pytest

from guap_teacher_mcp import common

# The reserved Windows device names must be neutralized as plain files.
BIDI_CONTROLS = re.compile(r"[\u202a-\u202e\u2066-\u2069]")

# A report download answering with `name` in Content-Disposition.
_REPORT_NAME = "Отчет.pdf"
_FIRST_REPORT = "/inside/professor/reports/900001/download"
_SECOND_REPORT = "/inside/professor/reports/900002/download"


def _saved_bytes(result: dict) -> bytes:
    """Read the downloaded file (plain helper: pathlib reads stay out of async tests)."""
    return Path(result["saved_to"]).read_bytes()


def _saved_path(result: dict) -> Path:
    """Resolve the saved file path (plain helper: pathlib stays out of async tests)."""
    return Path(result["saved_to"]).resolve()


def _report_route(name: str, payload: bytes) -> httpx.Response:
    """A report file offered by the portal under `name`.

    A header value is bytes on the wire: the portal sends a Cyrillic file
    name as raw UTF-8 (httpx decodes it back into the same name).
    """
    return httpx.Response(
        200,
        content=payload,
        headers={
            "content-disposition": f'attachment; filename="{name}"'.encode()
        },
    )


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


# --- an existing file is never replaced -------------------------------------


def _names(out: Path) -> list[str]:
    return sorted(path.name for path in out.iterdir())


@pytest.mark.asyncio
async def test_second_report_with_the_same_name_gets_a_suffix(
    call, portal, tmp_path
) -> None:
    # Two students named their file the same way. The second download must
    # not overwrite the first one: it is saved as имя_1.ext, and the answer
    # names the name that was taken.
    out = tmp_path / "out"
    portal.routes[_FIRST_REPORT] = _report_route(_REPORT_NAME, b"first student")
    portal.routes[_SECOND_REPORT] = _report_route(_REPORT_NAME, b"second student")
    first = await call("download_report", report_id=900001, save_dir=str(out))
    second = await call("download_report", report_id=900002, save_dir=str(out))
    assert Path(first["saved_to"]).name == _REPORT_NAME
    assert "renamed_from" not in first  # the name was free
    assert Path(second["saved_to"]).name == "Отчет_1.pdf"
    assert second["renamed_from"] == _REPORT_NAME
    assert _saved_bytes(first) == b"first student"  # the first file is intact
    assert _saved_bytes(second) == b"second student"
    assert second["size_bytes"] == len(b"second student")
    assert second["report_id"] == 900002
    assert _names(out) == ["Отчет.pdf", "Отчет_1.pdf"]


@pytest.mark.asyncio
async def test_same_content_twice_keeps_the_existing_file(
    call, portal, tmp_path
) -> None:
    # The very same file downloaded again is not a collision: the existing
    # file is left untouched (not even its mtime) and no copy appears.
    out = tmp_path / "out"
    portal.routes[_FIRST_REPORT] = _report_route(_REPORT_NAME, b"same bytes")
    first = await call("download_report", report_id=900001, save_dir=str(out))
    # A clearly old mtime: a rewrite inside the clock tick would look intact.
    os.utime(first["saved_to"], (1_000_000_000, 1_000_000_000))
    second = await call("download_report", report_id=900001, save_dir=str(out))
    assert second["saved_to"] == first["saved_to"]
    assert "renamed_from" not in second
    assert os.stat(first["saved_to"]).st_mtime == 1_000_000_000
    assert _names(out) == [_REPORT_NAME]


@pytest.mark.asyncio
async def test_repeating_a_renamed_download_reuses_the_suffixed_file(
    call, portal, tmp_path
) -> None:
    # The plain name is taken by other contents, the download already went
    # under the suffix: a repeat finds its own file there — same path, no
    # renamed_from, no _2.
    out = tmp_path / "out"
    out.mkdir()
    (out / _REPORT_NAME).write_bytes(b"someone else's file")
    portal.routes[_FIRST_REPORT] = _report_route(_REPORT_NAME, b"my download")
    first = await call("download_report", report_id=900001, save_dir=str(out))
    second = await call("download_report", report_id=900001, save_dir=str(out))
    assert Path(first["saved_to"]).name == "Отчет_1.pdf"
    assert first["renamed_from"] == _REPORT_NAME
    assert second["saved_to"] == first["saved_to"]
    assert "renamed_from" not in second
    assert _names(out) == ["Отчет.pdf", "Отчет_1.pdf"]
    assert (out / _REPORT_NAME).read_bytes() == b"someone else's file"


@pytest.mark.asyncio
async def test_suffix_skips_the_numbers_that_are_taken(
    call, portal, tmp_path
) -> None:
    # имя_1.ext is taken too: the next free number is used, nothing is
    # replaced.
    out = tmp_path / "out"
    out.mkdir()
    (out / _REPORT_NAME).write_bytes(b"first file")
    (out / "Отчет_1.pdf").write_bytes(b"second file")
    portal.routes[_FIRST_REPORT] = _report_route(_REPORT_NAME, b"third file")
    result = await call("download_report", report_id=900001, save_dir=str(out))
    assert Path(result["saved_to"]).name == "Отчет_2.pdf"
    assert result["renamed_from"] == _REPORT_NAME
    assert (out / _REPORT_NAME).read_bytes() == b"first file"
    assert (out / "Отчет_1.pdf").read_bytes() == b"second file"
    assert _saved_bytes(result) == b"third file"


@pytest.mark.asyncio
async def test_name_taken_by_a_directory_gets_a_suffix(
    call, portal, tmp_path
) -> None:
    # A directory under the file's name is a taken name like any other
    # (Windows refuses such an open with a permission error, not «exists»).
    out = tmp_path / "out"
    (out / _REPORT_NAME).mkdir(parents=True)
    portal.routes[_FIRST_REPORT] = _report_route(_REPORT_NAME, b"payload")
    result = await call("download_report", report_id=900001, save_dir=str(out))
    assert Path(result["saved_to"]).name == "Отчет_1.pdf"
    assert result["renamed_from"] == _REPORT_NAME
    assert (out / _REPORT_NAME).is_dir()
    assert _saved_bytes(result) == b"payload"


@pytest.mark.skipif(
    sys.platform != "win32",
    reason="case-insensitive file names are a Windows file system trait",
)
@pytest.mark.asyncio
async def test_collision_follows_the_file_system_not_the_spelling(
    call, portal, tmp_path
) -> None:
    # On a case-insensitive file system Report.pdf and report.pdf are one
    # name: the collision is decided by the exclusive create itself, so the
    # differently spelled download gets a suffix as well. Both the taken
    # name and the suffix follow the spelling the directory already has.
    out = tmp_path / "out"
    out.mkdir()
    (out / "Report.pdf").write_bytes(b"old")
    portal.routes[_FIRST_REPORT] = _report_route("report.pdf", b"new")
    result = await call("download_report", report_id=900001, save_dir=str(out))
    assert Path(result["saved_to"]).name == "Report_1.pdf"
    assert result["renamed_from"] == "Report.pdf"
    assert (out / "Report.pdf").read_bytes() == b"old"
    assert _saved_bytes(result) == b"new"
    assert _names(out) == ["Report.pdf", "Report_1.pdf"]


@pytest.mark.asyncio
async def test_download_url_reports_a_taken_name_the_same_way(
    call, portal, tmp_path
) -> None:
    # download_url shares the save: same suffix, same renamed_from.
    out = tmp_path / "out"
    url = "/storage/materials/900001/file.docx"
    portal.routes[url] = _report_route("Материалы.docx", b"first")
    first = await call("download_url", url=url, save_dir=str(out))
    portal.routes[url] = _report_route("Материалы.docx", b"second")
    second = await call("download_url", url=url, save_dir=str(out))
    assert Path(first["saved_to"]).name == "Материалы.docx"
    assert "renamed_from" not in first
    assert Path(second["saved_to"]).name == "Материалы_1.docx"
    assert second["renamed_from"] == "Материалы.docx"
    assert second["url"] == url
    assert (out / "Материалы.docx").read_bytes() == b"first"
