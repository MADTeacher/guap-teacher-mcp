"""Offline tests for the real GuapClient over httpx.MockTransport.

No network: the underlying httpx.Client of GuapClient is swapped for one
built on a MockTransport, so check_session's status interpretation and the
"never follow redirects" contract are tested against canned responses.
"""

from __future__ import annotations

from collections.abc import Callable

import httpx
import pytest

from guap_teacher_mcp.client import (
    GuapClient,
    NotAuthenticatedError,
    is_state_changing,
    lost_session_reason,
)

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


# --- lost-session verdict on the response itself ----------------------------


@pytest.mark.parametrize(
    ("status_code", "extra", "expected"),
    [
        # A healthy page is no session loss.
        (200, {"text": "<html><body>Профиль</body></html>"}, None),
        # An SSO login form served as 200 is.
        (
            200,
            {"text": '<html><body><form class="kc-form-login">login</form></body></html>'},
            "SSO login form returned",
        ),
        # Redirects out of the cabinet (SSO login) are session loss...
        (301, {"headers": {"location": "/oauth/login"}}, "redirect to /oauth/login"),
        (
            302,
            {"headers": {"location": "https://sso.guap.ru/oauth2/auth"}},
            "redirect to https://sso.guap.ru/oauth2/auth",
        ),
        (303, {"headers": {"location": "/oauth/login?next=/inside"}}, "redirect to /oauth/login?next=/inside"),
        (307, {"headers": {"location": "/oauth/login"}}, "redirect to /oauth/login"),
        (308, {"headers": {"location": "https://sso.guap.ru/x"}}, "redirect to https://sso.guap.ru/x"),
        # ...while redirects inside the cabinet are data, not session loss.
        (302, {"headers": {"location": "/inside/professor/tasks?page=2"}}, None),
        (302, {"headers": {"location": "https://pro.guap.ru/inside/profile"}}, None),
        # Neither a redirect nor a login form: no verdict.
        (404, {"text": "not found"}, None),
        (500, {"text": "boom"}, None),
    ],
)
def test_lost_session_reason(status_code, extra, expected) -> None:
    # Pure function: a redirect whose location leaves /inside/* (or a
    # 200 that is the SSO login form) names the reason; everything else
    # is None. check_session keeps its own stricter logic beside it.
    response = httpx.Response(status_code, **extra)
    assert lost_session_reason(response) == expected


def test_authenticated_get_raises_on_login_like_response() -> None:
    # The session verdict is taken on the page response itself: a login-like
    # answer raises instead of handing the login page to the caller.
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200, text='<html><body><form class="kc-form-login">login</form></body></html>'
        )

    with make_client(handler) as client:
        with pytest.raises(NotAuthenticatedError) as excinfo:
            client.authenticated_get("/inside/profile")
    assert "сессия недействительна" in str(excinfo.value)
    assert "SSO login form" in str(excinfo.value)


def test_authenticated_get_returns_healthy_200_as_is() -> None:
    # A healthy page passes the verdict untouched: the response itself is
    # handed back for parsing.
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/inside/profile"
        return httpx.Response(200, text="<html><body>Профиль</body></html>")

    with make_client(handler) as client:
        response = client.authenticated_get("/inside/profile")
    assert response.status_code == 200
    assert "Профиль" in response.text


def test_authenticated_get_returns_in_portal_redirect_as_is() -> None:
    # A redirect inside the cabinet is data, not session loss: it comes
    # back as is (and is not followed — follow_redirects is off).
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(302, headers={"location": "/inside/professor/tasks"})

    with make_client(handler) as client:
        response = client.authenticated_get("/inside/profile")
    assert response.status_code == 302
    assert response.headers["location"] == "/inside/professor/tasks"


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


def test_cookie_is_sent_only_to_portal_host() -> None:
    # The session cookie must never ride along to a foreign host.
    # httpx applies the client auth at send time; build_request + one pass
    # of the auth flow mirrors exactly what a real send would put on the
    # wire, without any network.
    client = GuapClient("PHPSESSID=SECRET")

    def built_request(url: str) -> httpx.Request:
        request = client._client.build_request("GET", url)
        next(client._client.auth.auth_flow(request))
        return request

    foreign_urls = [
        "https://pro.guap.ru.evil.example/x",
        "https://evil.example/pro.guap.ru/x",
        "https://evil.example/?next=https://pro.guap.ru",
    ]
    for url in foreign_urls:
        request = built_request(url)
        assert "cookie" not in request.headers, url
    request = built_request("https://pro.guap.ru/inside/profile")
    assert request.headers["cookie"] == "PHPSESSID=SECRET"
    client.close()


# --- read-only boundary ------------------------------------------------------

# Portal actions are plain links (/remove, /copy, /create): a read-only GET
# on them must be refused before any request is sent.
REFUSED_PATHS = [
    "/inside/professor/materials/900003/remove",
    "/inside/professor/materials/28/900003/copy",
    "/inside/professor/reports/900001/900002/create",
    "/inside/professor/tasks/900001/remove",
    "/inside/professor/notice/1/../../tasks/1/remove",  # httpx normalizes to a remove
    "/inside/professor/tasks/1/%2e%2e/2/remove",  # percent-encoded traversal
    "/inside/logout",
    "/inside/professor/materials/store",
    "/inside/professor/tasks/1/update",
]

ALLOWED_PATHS = [
    "/inside/profile",
    "/inside/professor/reports",
    "/inside/professor/tasks/900001/show",
    "/inside/professor/tasks/28/900001/edit",
    "/inside/professor/reports/900001/edit",
    "/inside/professor/reports/900001/download",
    "/inside/professor/materials/28/900003/edit",
    "/inside/professor/materials",
    "/inside/students/classes/schedule/day/2026-11-27",
    "/inside/professor/notice/5/28",
    "/inside/groups/7434/info",
]


def test_readonly_client_refuses_state_changing_routes() -> None:
    # The pure function, including obfuscations the plain paths do not show:
    # a foreign-case segment and a percent-encoded verb.
    assert is_state_changing("/inside/professor/tasks/1/Remove")
    assert is_state_changing("/inside/professor/tasks/1/%72emove")
    for path in ALLOWED_PATHS:
        assert not is_state_changing(path), path

    hits: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        hits.append(request.url.path)
        return httpx.Response(200, text="ok")

    with make_client(handler) as client:
        for path in REFUSED_PATHS:
            with pytest.raises(PermissionError) as excinfo:
                client.get(path)
            assert "read-only client refuses" in str(excinfo.value)
            # The path is interpolated with !r: quoting is visible in the
            # message, so control characters in the path cannot hide there.
            assert repr(path) in str(excinfo.value)
    assert hits == []  # refused without a request


def test_client_get_readonly_false_allows_form_routes() -> None:
    hits: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        hits.append(request.url.path)
        return httpx.Response(200, text="ok")

    form_paths = [
        "/inside/professor/materials/create",
        "/inside/professor/notice/create/28",
    ]
    with make_client(handler) as client:
        for path in form_paths:
            response = client.get(path, readonly=False)
            assert response.status_code == 200
    assert hits == form_paths


# A path the URL parser rejects (a non-printable character, an invalid
# port) must fail closed: it counts as state-changing, so the read-only
# boundary refuses it before anything is built or sent.
UNPARSEABLE_PATHS = [
    "/inside/professor/tasks/900001\x00show",  # non-printable ASCII
    "https://pro.guap.ru:bad/inside/profile",  # invalid port
]


def test_readonly_boundary_fails_closed_on_unparseable_paths() -> None:
    for path in UNPARSEABLE_PATHS:
        assert is_state_changing(path), path

    # Valid absolute portal URLs must stay on the allowed side of the same
    # branch.
    assert not is_state_changing("https://pro.guap.ru/inside/profile")

    def handler(request: httpx.Request) -> httpx.Response:
        raise AssertionError("no request may even be built")

    with make_client(handler) as client:
        for path in UNPARSEABLE_PATHS:
            with pytest.raises(PermissionError):
                client.get(path)
