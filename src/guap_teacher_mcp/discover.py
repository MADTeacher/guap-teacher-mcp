"""Route discovery for the teacher side of pro.guap.ru.

The teacher-facing routes are not documented anywhere public, so this module
walks the authenticated cabinet, collects every /inside/* link it can see and
probes the safe ones (politely, with a delay) to build a route map:

    pattern  ->  path with numeric ids replaced by {id}
    status   ->  HTTP status (200 = real page for this account,
                 302 = login redirect, 404 = not a route,
                 0 = seen as a link but not probed yet)
    title    ->  page title (h3.page__title or <title>)
    found_on ->  page where the link was first seen ("" for start pages)

Action links (/remove, /copy, /create and the like) are listed with
status=0 but never requested — and so are file links (/file, /download:
see is_crawl_skipped) and the sections this server does not serve. Keep it
read-only.

is_own_profile tells the teacher's own profile page — the start path —
from every other cabinet path: the prompt-injection guard leaves that page
alone (see common.PROFILE_SKIPPED_NOTE).
"""

from __future__ import annotations

import re
import time
from collections import deque
from dataclasses import asdict, dataclass
from urllib.parse import unquote

import httpx
from bs4 import BeautifulSoup

from .client import GuapClient, is_state_changing
from .pages import visible_text

NUMERIC_SEGMENT = re.compile(r"/\d+(?=[/?#]|$)")

DEFAULT_START_PATH = "/inside/profile"

# The teacher's own profile page — where discovery starts and the one page
# the prompt-injection guard leaves alone (see is_own_profile).
OWN_PROFILE_PATH = DEFAULT_START_PATH

# Links a crawl leaves alone although a GET on them changes nothing:
# file answers — the bytes are of no use to a route map, and downloads
# belong to download_report / download_url ...
FILE_LINK_RE = re.compile(r"/(file|download)$")
# ... and the unserved sections (AGENTS.md): OP summaries and mark
# statistics are not automated.
UNSERVED_SECTIONS = ("/inside/summary", "/inside/evaluation")


@dataclass
class RouteInfo:
    pattern: str
    status: int
    redirect: str | None = None
    title: str | None = None
    found_on: str = ""


def normalize_pattern(path: str) -> str:
    """Collapse numeric path segments: /inside/profile/123 -> /inside/profile/{id}."""
    return NUMERIC_SEGMENT.sub("/{id}", path)


def _inside_path(href: str) -> str | None:
    """The /inside/* path behind an anchor href, or None.

    Query and fragment are dropped, the trailing slash is stripped (unless
    the path becomes empty), and only paths starting with /inside (but not
    /inside itself) count. Absolute links are parsed properly: they must
    point at exactly pro.guap.ru, so a foreign link whose query merely
    mentions a cabinet URL is not mistaken for a cabinet path. A href that
    cannot be parsed (bad port, control character, malformed punycode) is
    not a cabinet link: None, never an exception.
    """
    try:
        url = httpx.URL(href)
        scheme, host, path = url.scheme, url.host, url.path
    except (httpx.InvalidURL, UnicodeError):
        # httpx.InvalidURL (bad port/control chars) and idna errors
        # (UnicodeError, raised lazily on .host) both mean: unparseable.
        return None
    if (scheme or host) and host != "pro.guap.ru":
        return None
    path = path.rstrip("/") or path
    if path.startswith("/inside") and path != "/inside":
        return path
    return None


def extract_inside_links(html: str) -> set[str]:
    """Collect absolute /inside/* paths (without query strings) from a page."""
    soup = BeautifulSoup(html, "html.parser")
    links: set[str] = set()
    for anchor in soup.find_all("a", href=True):
        href = anchor["href"].strip()
        if not href:
            continue
        path = _inside_path(href)
        if path is not None:
            links.add(path)
    return links


def extract_inside_links_labeled(html: str) -> list[dict[str, str]]:
    """Collect /inside/* links with their visible anchor texts, sorted by path."""
    soup = BeautifulSoup(html, "html.parser")
    labeled: dict[str, str] = {}
    for anchor in soup.find_all("a", href=True):
        href = anchor["href"].strip()
        if not href:
            continue
        path = _inside_path(href)
        if path is None:
            continue
        # The label goes to the model, so only visibly rendered text may
        # carry it (a hidden span inside an anchor would leak otherwise).
        text = visible_text(anchor, " ", strip=True)
        labeled.setdefault(path, text)
    return [{"path": p, "text": t} for p, t in sorted(labeled.items())]


def page_title(html: str) -> str | None:
    """Best-effort page title: h3.page__title first, then <title>."""
    soup = BeautifulSoup(html, "html.parser")
    node = soup.select_one("h3.page__title") or soup.title
    if node is None:
        return None
    text = node.get_text(" ", strip=True)
    return text[:120] or None


def is_crawl_skipped(path: str) -> bool:
    """True for a cabinet link discover_routes lists but never requests.

    File answers — paths ending in /file or /download — and the unserved
    sections: OP summaries and mark statistics (/inside/summary/*,
    /inside/evaluation/*). The path is percent-decoded first, like
    is_state_changing does; a path the URL parser rejects counts as
    skipped (fail closed).
    """
    try:
        normalized = unquote(httpx.URL(path).path)
    except (httpx.InvalidURL, UnicodeError):
        return True
    if FILE_LINK_RE.search(normalized):
        return True
    return any(
        normalized == root or normalized.startswith(root + "/")
        for root in UNSERVED_SECTIONS
    )


def is_own_profile(path: str) -> bool:
    """True for the teacher's own profile page (/inside/profile).

    The guard does not scan that page: its rules are tuned for student
    submissions, and on the profile's own text they give false flags. The
    path is normalized the way is_crawl_skipped does it (query string and
    fragment dropped, percent-decoded, trailing slash stripped), so every
    spelling of a link counts — /inside/profile/, /inside/profile?x=1,
    /inside/%70rofile. The comparison is exact: /inside/profile/{id} is a
    student's or a colleague's card, another page. A path the URL parser
    rejects is not the profile (the guard scans it: fail closed).
    """
    try:
        normalized = unquote(httpx.URL(path).path).rstrip("/")
    except (httpx.InvalidURL, UnicodeError):
        return False
    return normalized == OWN_PROFILE_PATH


def _register_seen(routes: dict[str, RouteInfo], pattern: str, found_on: str) -> None:
    """Record a pattern discovered as a link on another page (not probed yet)."""
    if pattern not in routes:
        routes[pattern] = RouteInfo(pattern=pattern, status=0, found_on=found_on)


def discover_routes(
    client: GuapClient,
    start_paths: tuple[str, ...] = (DEFAULT_START_PATH,),
    crawl: bool = False,
    max_requests: int = 40,
    delay_s: float = 0.3,
) -> dict:
    """Walk the cabinet and build a route map.

    Always: fetch the start pages and list every /inside/* link found there
    with status=0 (seen, not requested). With crawl=True the found links are
    also fetched (breadth-first) and parsed for more links. Action links
    (/remove, /copy, /create and the like — see client.is_state_changing),
    file links and the unserved sections (see is_crawl_skipped) are listed
    but never requested. Total GET requests are bounded by max_requests.
    """
    routes: dict[str, RouteInfo] = {}
    # (path, extract_links) pairs: only start pages are parsed for links
    # unless crawl=True.
    queue: deque[tuple[str, bool]] = deque(
        (path, True) for path in dict.fromkeys(start_paths)
    )
    queued = {path for path, _ in queue}

    requests_done = 0
    while queue and requests_done < max_requests:
        path, want_links = queue.popleft()

        response = client.get(path)
        requests_done += 1
        time.sleep(delay_s)

        pattern = normalize_pattern(path)
        info = routes.get(pattern)
        if info is None:
            info = RouteInfo(pattern=pattern, status=response.status_code)
            routes[pattern] = info
        info.status = response.status_code
        info.redirect = response.headers.get("location")

        if response.status_code == 200:
            if "kc-form-login" in response.text:
                info.title = "SSO login form (session expired?)"
            else:
                info.title = page_title(response.text)
                if want_links:
                    for link in sorted(extract_inside_links(response.text)):
                        _register_seen(routes, normalize_pattern(link), path)
                        if (
                            crawl
                            and link not in queued
                            and not is_state_changing(link)
                            and not is_crawl_skipped(link)
                        ):
                            queued.add(link)
                            queue.append((link, crawl))

    ordered = sorted(
        routes.values(),
        key=lambda r: (r.status != 200, r.pattern),
    )
    return {
        "requests_done": requests_done,
        "routes": [asdict(r) for r in ordered],
        "hint": "status=0 means the link was seen but not probed yet; "
        "raise max_requests or set crawl=True to probe everything; "
        "action links such as /remove, /copy, /create are never requested, "
        "nor are file links (/file, /download) and the unserved sections "
        "/inside/summary and /inside/evaluation",
    }
