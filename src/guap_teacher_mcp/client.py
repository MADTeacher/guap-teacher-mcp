"""HTTP client for the server-rendered pro.guap.ru pages.

pro.guap.ru has no public JSON API: the cabinet is a set of Laravel-rendered
HTML pages guarded by session cookies (PHPSESSID) issued after Keycloak SSO.
This client carries those cookies and never follows redirects, so a lost
session is recognized on the response itself (`lost_session_reason`): a
redirect out of the cabinet or the SSO login form served as a page answer.
Page fetches go through `authenticated_get`, which turns such an answer
into NotAuthenticatedError; `check_session` keeps its own stricter probe
of /inside/profile for the explicit status check.

The server uses one client per process (rebuilt when the stored cookie
changes) and serializes portal access, so no two requests ever overlap.
"""

from __future__ import annotations

import re
from typing import Optional
from urllib.parse import unquote

import httpx

BASE_URL = "https://pro.guap.ru"

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"
)

# Portal actions are plain links (/remove, /copy, /create), not forms, so a
# GET on them can change data. One regex, checked for every read-only get:
# the list is deliberately wider than the verbs seen on the portal
# (fail closed).
_STATE_CHANGING = re.compile(
    r"/(remove|copy|create|transfer|delete|destroy|store|logout|update)(/|$)",
    re.IGNORECASE,
)


def _normalized_path(path: str) -> str:
    """Percent-decoded path of `path` (httpx.URL keeps absolute URLs intact)."""
    return unquote(httpx.URL(path).path)


def is_state_changing(path: str) -> bool:
    """True when a GET on `path` could change portal state.

    Pure function: the path is percent-decoded and normalized
    (httpx.URL(path).path, so absolute portal URLs and query strings are
    fine) before checking for a ``..`` segment or an action verb segment.
    A path the URL parser rejects (an invalid port, non-printable
    characters) counts as state-changing: fail closed.
    """
    try:
        normalized = _normalized_path(path)
    except (httpx.InvalidURL, UnicodeError):
        return True
    if ".." in normalized.split("/"):
        return True
    return bool(_STATE_CHANGING.search(normalized))


class NotAuthenticatedError(RuntimeError):
    """Raised when an action requires a stored session that is missing."""


class _PortalCookies(httpx.Auth):
    """Attach the session cookie only to requests aimed at the portal host.

    A client-level Cookie header would ride along on every request, so a
    foreign download URL would receive the teacher's session cookies
    (portal cabinet + SSO). With this auth flow, a request to any other
    host goes out without them.
    """

    def __init__(self, cookie: str):
        self._cookie = cookie

    def auth_flow(self, request: httpx.Request):
        if request.url.host == "pro.guap.ru":
            request.headers["Cookie"] = self._cookie
        yield request


def lost_session_reason(response: httpx.Response) -> Optional[str]:
    """Session-loss verdict for a page response (pure function).

    A redirect whose location leaves the cabinet (not an /inside/* path —
    neither starting with /inside nor pointing at ://pro.guap.ru/inside),
    or the SSO login form served as a 200 page, names the reason; anything
    else (healthy pages, in-portal redirects, error answers) is None.
    `check_session` deliberately stays stricter: there ANY redirect on
    /inside/profile means «not authenticated».
    """
    if response.status_code in (301, 302, 303, 307, 308):
        location = response.headers.get("location", "?")
        if location.startswith("/inside") or "://pro.guap.ru/inside" in location:
            return None
        return f"redirect to {location}"
    if response.status_code == 200 and "kc-form-login" in response.text:
        return "SSO login form returned"
    return None


class GuapClient:
    """Cookie-authenticated HTTP client for /inside/* pages."""

    def __init__(self, cookie: str):
        self._client = httpx.Client(
            base_url=BASE_URL,
            auth=_PortalCookies(cookie),
            headers={"User-Agent": USER_AGENT},
            timeout=30.0,
            follow_redirects=False,
        )

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> "GuapClient":
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

    def get(
        self,
        path: str,
        params: Optional[dict[str, str | int]] = None,
        *,
        readonly: bool = True,
    ) -> httpx.Response:
        """GET an /inside/* page. Redirects are NOT followed.

        The read-only boundary: with the default `readonly=True`,
        state-changing routes (action verbs such as /remove, /copy, /create
        or a ``..`` segment — see `is_state_changing`) raise PermissionError
        before any request is sent. Write tools that must fetch a form page
        pass `readonly=False` explicitly.
        """
        if readonly and is_state_changing(path):
            # The raw path keeps the message safe for paths httpx cannot
            # normalize (fail-closed branch of is_state_changing).
            raise PermissionError(f"read-only client refuses {path}")
        response = self._client.get(path, params=params)
        return response

    def authenticated_get(
        self,
        path: str,
        params: Optional[dict[str, str | int]] = None,
        *,
        readonly: bool = True,
    ) -> httpx.Response:
        """GET an /inside/* page and judge the session on the answer.

        A login-like response (see `lost_session_reason` — a redirect out
        of the cabinet, or the SSO login form served as 200) raises
        NotAuthenticatedError instead of returning the page; everything
        else — including in-portal redirects — comes back as is. This is
        what replaced the pre-flight check_session probe of every tool
        call (F12): one request instead of two.
        """
        response = self.get(path, params, readonly=readonly)
        reason = lost_session_reason(response)
        if reason is not None:
            raise NotAuthenticatedError(f"сессия недействительна: {reason}")
        return response

    def post_form(
        self, path: str, data: dict[str, str] | list[tuple[str, str]]
    ) -> httpx.Response:
        """POST a form to an /inside/* route (Laravel method overrides such
        as _method=PATCH are carried in `data`). Redirects are NOT followed,
        so a 302 after a successful submit can be told apart from errors."""
        return self._client.post(
            path, data=data, headers={"Referer": BASE_URL + path}
        )

    def post_multipart(
        self,
        path: str,
        data: dict[str, str] | list[tuple[str, str]],
        files: Optional[dict[str, tuple[str, bytes]]] = None,
    ) -> httpx.Response:
        """POST a multipart/form-data form (file uploads; `files` maps the
        input name to (filename, payload) tuples, e.g. {"file": ("a.pdf",
        b"...")}). Redirects are NOT followed, same contract as post_form."""
        return self._client.post(
            path,
            data=data,
            files=files or {},
            headers={"Referer": BASE_URL + path},
        )

    def check_session(self) -> tuple[bool, str]:
        """Check whether the stored session is still valid.

        Stricter than `lost_session_reason`: any redirect on
        /inside/profile means «not authenticated». Used only by the
        explicit status tools (check_auth_status, discover_teacher_routes)
        — ordinary page fetches judge the session on the response itself
        (`authenticated_get`), without a probe request.

        Returns (is_valid, human_readable_status).
        """
        try:
            response = self.get("/inside/profile")
        except httpx.HTTPError as exc:
            return False, f"network error: {exc}"

        if response.status_code in (301, 302, 303, 307, 308):
            location = response.headers.get("location", "?")
            return False, f"not authenticated (redirect to {location})"
        if response.status_code == 404:
            return False, "HTTP 404 for /inside/profile (unexpected)"
        if response.status_code == 200:
            if "kc-form-login" in response.text:
                return False, "SSO login form returned instead of profile"
            return True, "session is valid"
        return False, f"HTTP {response.status_code}"
