"""Offline tests for the real GuapClient over httpx.MockTransport.

No network: the underlying httpx.Client of GuapClient is swapped for one
built on a MockTransport, so check_session's status interpretation and the
"never follow redirects" contract are tested against canned responses.
"""

from __future__ import annotations

from typing import Callable

import httpx

from guap_teacher_mcp.client import GuapClient

COOKIE = "PHPSESSID=offline-test"


def make_client(handler: Callable[[httpx.Request], httpx.Response]) -> GuapClient:
    """A GuapClient whose httpx.Client runs on the given MockTransport."""
    client = GuapClient(COOKIE)
    original = client._client
    client._client = httpx.Client(
        base_url="https://pro.guap.ru",
        headers={"Cookie": COOKIE, "User-Agent": "offline-test"},
        transport=httpx.MockTransport(handler),
        follow_redirects=False,
    )
    original.close()
    return client


def test_check_session_valid_200_sends_cookie() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.host == "pro.guap.ru"
        assert request.url.path == "/inside/profile"
        assert request.headers["Cookie"] == COOKIE
        return httpx.Response(200, text="<html><body>Профиль</body></html>")

    with make_client(handler) as client:
        valid, status = client.check_session()
    assert valid is True
    assert status == "session is valid"


def test_check_session_sso_login_form_is_invalid() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200, text='<html><body><form class="kc-form-login">login</form></body></html>'
        )

    with make_client(handler) as client:
        valid, status = client.check_session()
    assert valid is False
    assert "SSO login form" in status


def test_check_session_redirect_is_not_followed() -> None:
    requested: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requested.append(request.url.path)
        return httpx.Response(302, headers={"location": "/oauth/login"})

    with make_client(handler) as client:
        response = client.get("/inside/profile")
        assert response.status_code == 302
        assert response.headers["location"] == "/oauth/login"
        valid, status = client.check_session()
    # follow_redirects is off: /oauth/login itself is never fetched.
    assert requested == ["/inside/profile", "/inside/profile"]
    assert valid is False
    assert "not authenticated" in status
    assert "/oauth/login" in status


def test_check_session_404() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(404, text="not found")

    with make_client(handler) as client:
        valid, status = client.check_session()
    assert valid is False
    assert status == "HTTP 404 for /inside/profile (unexpected)"


def test_check_session_500() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, text="boom")

    with make_client(handler) as client:
        valid, status = client.check_session()
    assert valid is False
    assert status == "HTTP 500"


def test_check_session_network_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("network down")

    with make_client(handler) as client:
        valid, status = client.check_session()
    assert valid is False
    assert status.startswith("network error:")
    assert "network down" in status
