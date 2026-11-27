"""Offline tests for the real GuapClient POST transport over httpx.MockTransport.

The tool-layer tests run on FakeClient, so the real post_form/post_multipart
code paths never execute there. These tests drive them on a MockTransport
(make_client from test_client — imported, not duplicated): the urlencoded
and multipart bodies, the session cookie on the wire, and the "a 302 comes
back as is" contract (redirects are never followed).
"""

from __future__ import annotations

import re
from urllib.parse import parse_qs

import httpx
from test_client import COOKIE, make_client

REPORT_PATH = "/inside/professor/reports/900001"


def test_post_form_sends_urlencoded_body_and_cookie() -> None:
    captured: dict[str, str] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["path"] = request.url.path
        captured["body"] = request.read().decode("utf-8")
        captured["content_type"] = request.headers["content-type"]
        captured["cookie"] = request.headers.get("cookie", "")
        captured["referer"] = request.headers.get("referer", "")
        return httpx.Response(302, headers={"location": REPORT_PATH})

    with make_client(handler) as client:
        response = client.post_form(
            REPORT_PATH,
            {"status": "принят", "markPoint": "8", "_method": "PATCH"},
        )

    # A 302 comes back as is: redirects are not followed.
    assert response.status_code == 302
    assert response.headers["location"] == REPORT_PATH
    assert captured["path"] == REPORT_PATH
    assert captured["content_type"].startswith("application/x-www-form-urlencoded")
    # The form fields are urlencoded in the body: parse them back.
    assert parse_qs(captured["body"]) == {
        "status": ["принят"],
        "markPoint": ["8"],
        "_method": ["PATCH"],
    }
    assert captured["cookie"] == COOKIE
    assert captured["referer"] == "https://pro.guap.ru" + REPORT_PATH


def _multipart_parts(body: bytes, content_type: str) -> dict[str, dict]:
    """Parse a multipart/form-data body into {name: {filename, payload}}."""
    boundary = re.search(r"boundary=([^;]+)", content_type).group(1).encode()
    parts: dict[str, dict] = {}
    for chunk in body.split(b"--" + boundary):
        chunk = chunk.strip(b"\r\n")
        if not chunk or chunk == b"--":
            continue
        head, _, payload = chunk.partition(b"\r\n\r\n")
        name = re.search(rb'name="([^"]+)"', head).group(1).decode()
        filename = re.search(rb'filename="([^"]+)"', head)
        parts[name] = {
            "filename": filename.group(1).decode() if filename else None,
            "payload": payload,
        }
    return parts


def test_post_multipart_carries_fields_and_file() -> None:
    captured: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["path"] = request.url.path
        captured["content_type"] = request.headers["content-type"]
        captured["cookie"] = request.headers.get("cookie", "")
        captured["body"] = request.read()
        return httpx.Response(302, headers={"location": "/inside/professor/materials"})

    with make_client(handler) as client:
        response = client.post_multipart(
            "/inside/professor/materials",
            {"subject": "900003", "comment": "проверено"},
            files={"file": ("otchet.pdf", b"%PDF-1.4 synthetic")},
        )

    # A 302 comes back as is: redirects are not followed.
    assert response.status_code == 302
    assert captured["path"] == "/inside/professor/materials"
    assert captured["cookie"] == COOKIE
    assert str(captured["content_type"]).startswith("multipart/form-data")
    # The file rides under its field name with its file name; the plain
    # form fields come along without a filename.
    parts = _multipart_parts(captured["body"], str(captured["content_type"]))
    assert parts["file"] == {"filename": "otchet.pdf", "payload": b"%PDF-1.4 synthetic"}
    assert parts["subject"] == {"filename": None, "payload": b"900003"}
    assert parts["comment"]["payload"] == "проверено".encode()
