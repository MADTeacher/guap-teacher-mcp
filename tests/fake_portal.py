"""Offline stand-in for GuapClient (see src/guap_teacher_mcp/client.py).

FakeClient answers the requests of server.py tools from a dict of routes —
no network, no sleeps, no real portal. Later tasks build their red-then-
green tests for the tool layer on top of it, so its interface is the
harness contract:

    FakeClient(routes=None, *, session_valid=True)
      routes  — {request_path: httpx.Response | callable(arg) -> httpx.Response};
                a route callable receives the GET `params` (POST: the form
                `data`) and may raise (e.g. httpx.ConnectError) to simulate
                network failures; unknown paths get Response(404, "not found").
      session_valid — what check_session() reports.
      calls   — one entry per request:
                  GET:  {"method": "GET", "path", "params", "readonly"}
                  POST: {"method": "POST", "path", "data", "files"}
      check_session_calls — counter for check_session() probes.
"""

from __future__ import annotations

from typing import Callable, Optional, Union

import httpx

from guap_teacher_mcp.client import (
    NotAuthenticatedError,
    is_state_changing,
    lost_session_reason,
)

RouteHandler = Union[httpx.Response, Callable[[Optional[dict]], httpx.Response]]


class FakeClient:
    """Mirror of the GuapClient surface the tools rely on."""

    def __init__(
        self,
        routes: Optional[dict[str, RouteHandler]] = None,
        *,
        session_valid: bool = True,
    ) -> None:
        self.routes: dict[str, RouteHandler] = dict(routes or {})
        self.session_valid = session_valid
        self.calls: list[dict] = []
        self.check_session_calls = 0

    def _respond(self, path: str, arg: Optional[dict]) -> httpx.Response:
        route = self.routes.get(path)
        if route is None:
            return httpx.Response(404, text="not found")
        if callable(route):
            return route(arg)
        return route

    # -- GuapClient interface ------------------------------------------------

    def get(
        self, path: str, params: Optional[dict] = None, *, readonly: bool = True
    ) -> httpx.Response:
        """GET a page; the readonly keyword is recorded and enforced like in
        GuapClient (the same is_state_changing check — one source of truth)."""
        if readonly and is_state_changing(path):
            raise PermissionError(f"read-only client refuses {path}")
        self.calls.append(
            {"method": "GET", "path": path, "params": params, "readonly": readonly}
        )
        return self._respond(path, params)

    def authenticated_get(
        self, path: str, params: Optional[dict] = None, *, readonly: bool = True
    ) -> httpx.Response:
        """Mirror of GuapClient.authenticated_get: the session verdict comes
        from the real lost_session_reason (one source of truth), so a
        login-like canned response raises like the real client would."""
        response = self.get(path, params, readonly=readonly)
        reason = lost_session_reason(response)
        if reason is not None:
            raise NotAuthenticatedError(f"сессия недействительна: {reason}")
        return response

    def post_form(self, path: str, data: dict) -> httpx.Response:
        self.calls.append(
            {"method": "POST", "path": path, "data": data, "files": None}
        )
        return self._respond(path, data)

    def post_multipart(
        self, path: str, data: dict, files: Optional[dict] = None
    ) -> httpx.Response:
        self.calls.append(
            {"method": "POST", "path": path, "data": data, "files": files}
        )
        return self._respond(path, data)

    def check_session(self) -> tuple[bool, str]:
        """Report validity from the constructor flag; counted, not recorded."""
        self.check_session_calls += 1
        if self.session_valid:
            return True, "session is valid"
        return False, "not authenticated (redirect to /oauth/login)"

    def close(self) -> None:
        pass

    def __enter__(self) -> "FakeClient":
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()
