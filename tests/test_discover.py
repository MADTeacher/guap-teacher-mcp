"""Offline tests for the HTML route-discovery helpers (no network)."""

import httpx
from fake_portal import FakeClient

from guap_teacher_mcp.discover import (
    _inside_path,
    discover_routes,
    extract_inside_links,
    extract_inside_links_labeled,
    is_crawl_skipped,
    is_own_profile,
    normalize_pattern,
    page_title,
)

PROFILE_HTML = """
<html>
  <head><title>Личный кабинет</title></head>
  <body>
    <h3 class="text-center">Иванов Иван Иванович</h3>
    <nav>
      <a href="/inside/student/tasks/">Задания</a>
      <a href="/inside/student/tasks/123">Задание 123</a>
      <a href="https://pro.guap.ru/inside/student/materials">Материалы</a>
      <a href="https://drive.google.com/file/x">Внешний файл</a>
      <a href="/news">Новости</a>
      <a href="/inside/profile/456#anchor">Преподаватель</a>
      <a href="/inside/student/tasks/?semester=26">Семестр</a>
    </nav>
  </body>
</html>
"""

TITLE_HTML = """
<html><body><h3 class="page__title">Проверка отчётов</h3></body></html>
"""


def test_normalize_pattern_collapses_ids() -> None:
    assert normalize_pattern("/inside/profile/123") == "/inside/profile/{id}"
    assert normalize_pattern("/inside/student/tasks/9/reports/77") == (
        "/inside/student/tasks/{id}/reports/{id}"
    )
    assert normalize_pattern("/inside/profile") == "/inside/profile"


def test_inside_path_accepts_cabinet_links() -> None:
    # Query and fragment dropped, trailing slash stripped, scheme and host
    # case-insensitive: absolute links must point at exactly pro.guap.ru.
    assert _inside_path("/inside/x?y=1#z") == "/inside/x"
    assert _inside_path("https://pro.guap.ru/inside/x/") == "/inside/x"
    assert _inside_path("HTTPS://PRO.GUAP.RU/inside/x") == "/inside/x"


def test_inside_path_rejects_foreign_and_bare_paths() -> None:
    # A foreign host (even impersonating the portal) and links whose query
    # merely mentions the cabinet are not cabinet paths.
    assert _inside_path("https://pro.guap.ru.evil.example/inside/x") is None
    assert _inside_path("https://evil.example/?next=https://pro.guap.ru/inside/x") is None
    assert _inside_path("/outside/x") is None
    assert _inside_path("/inside") is None
    assert _inside_path("//evil.example/inside/x") is None


def test_inside_path_returns_none_for_unparseable_hrefs() -> None:
    # A href that cannot be parsed (bad port, control character, malformed
    # punycode label) is not a cabinet link and must not raise.
    assert _inside_path("https://example.com:abc/inside/x") is None
    assert _inside_path("\x7f") is None
    assert _inside_path("https://xn--a.example/inside/x") is None


def test_extract_functions_skip_unparseable_links() -> None:
    # One broken href on a page must not take the whole link scan down.
    page = """
<html><body>
  <a href="/inside/profile">Профиль</a>
  <a href="https://example.com:abc/inside/x">Битая ссылка</a>
</body></html>
"""
    assert extract_inside_links(page) == {"/inside/profile"}
    labeled = extract_inside_links_labeled(page)
    assert [item["path"] for item in labeled] == ["/inside/profile"]
    assert [item["text"] for item in labeled] == ["Профиль"]


def test_extract_functions_skip_blank_hrefs() -> None:
    # href="" or spaces only: stripped to "" and dropped, never a path.
    page = (
        "<html><body>"
        '<a href="/inside/profile">Профиль</a>'
        '<a href="">пустая</a>'
        '<a href="   ">пробелы</a>'
        "</body></html>"
    )
    assert extract_inside_links(page) == {"/inside/profile"}
    labeled = extract_inside_links_labeled(page)
    assert [item["path"] for item in labeled] == ["/inside/profile"]
    assert [item["text"] for item in labeled] == ["Профиль"]


def test_extract_inside_links_filters_and_dedupes() -> None:
    links = extract_inside_links(PROFILE_HTML)
    assert links == {
        "/inside/student/tasks",  # query stripped, merged with the plain one
        "/inside/student/tasks/123",
        "/inside/student/materials",
        "/inside/profile/456",
    }


def test_extract_inside_links_labeled_keeps_texts() -> None:
    labeled = extract_inside_links_labeled(PROFILE_HTML)
    by_path = {item["path"]: item["text"] for item in labeled}
    assert by_path["/inside/student/tasks"] == "Задания"
    assert by_path["/inside/profile/456"] == "Преподаватель"
    assert "/news" not in by_path
    assert all(not path.startswith("http") for path in by_path)


def test_page_title_prefers_page_title_class() -> None:
    assert page_title(TITLE_HTML) == "Проверка отчётов"
    assert page_title(PROFILE_HTML) == "Личный кабинет"  # falls back to <title>


def test_discover_routes_titles_expired_session_by_login_form(monkeypatch) -> None:
    # A 200 answer whose body carries the SSO login form is an expired
    # session, not a real page: the route gets the warning title.
    monkeypatch.setattr("guap_teacher_mcp.discover.time.sleep", lambda _s: None)
    login_page = '<html><body><form class="kc-form-login">login</form></body></html>'
    client = FakeClient({"/inside/profile": httpx.Response(200, text=login_page)})

    result = discover_routes(client, max_requests=1)

    route = next(r for r in result["routes"] if r["pattern"] == "/inside/profile")
    assert route["status"] == 200
    assert route["title"] == "SSO login form (session expired?)"
    assert result["requests_done"] == 1


def test_discover_routes_never_queues_action_links(monkeypatch) -> None:
    # Action links (/remove, /copy, /create) are registered as seen (status 0)
    # but never queued — neither on the start page nor while crawling.
    monkeypatch.setattr("guap_teacher_mcp.discover.time.sleep", lambda _s: None)
    start_page = """
<html><body>
  <a href="/inside/professor/materials">Материалы</a>
  <a href="/inside/professor/materials/900003/remove">Удалить</a>
  <a href="/inside/professor/materials/28/900003/copy">Копировать</a>
  <a href="/inside/professor/reports/900001/900002/create">Создать отчёт</a>
  <a href="/inside/professor/tasks/900001/show">Задание</a>
</body></html>
"""
    client = FakeClient({"/inside/profile": httpx.Response(200, text=start_page)})
    result = discover_routes(client, crawl=True, max_requests=10)

    requested = [c["path"] for c in client.calls]
    assert requested == [
        "/inside/profile",
        "/inside/professor/materials",
        "/inside/professor/tasks/900001/show",
    ]
    statuses = {r["pattern"]: r["status"] for r in result["routes"]}
    # Seen but never requested.
    assert statuses["/inside/professor/materials/{id}/remove"] == 0
    assert statuses["/inside/professor/materials/{id}/{id}/copy"] == 0
    assert statuses["/inside/professor/reports/{id}/{id}/create"] == 0
    # Harmless links were probed.
    assert statuses["/inside/professor/materials"] == 404
    assert statuses["/inside/professor/tasks/{id}/show"] == 404
    assert result["requests_done"] == 3
    assert "never requested" in result["hint"]


def test_is_crawl_skipped_names_files_and_unserved_sections() -> None:
    # File answers: the assignment file (hash instead of an id), report
    # downloads, material files.
    assert is_crawl_skipped("/inside/professor/tasks/abc123def456/download")
    assert is_crawl_skipped("/inside/professor/reports/900001/download")
    assert is_crawl_skipped("/inside/professor/materials/28/900003/file")
    # OP summaries and mark statistics: the root and everything below it.
    for path in ("/inside/summary", "/inside/summary/28", "/inside/evaluation/stats"):
        assert is_crawl_skipped(path), path
    # Ordinary pages stay crawlable — a look-alike prefix is not a section.
    for path in (
        "/inside/professor/tasks",
        "/inside/professor/tasks/900001/show",
        "/inside/summaries",
        "/inside/evaluation-form",
        "/inside/professor/materials/900003/file-archive",
    ):
        assert not is_crawl_skipped(path), path
    # The path is percent-decoded first: an encoded bypass is still skipped.
    assert is_crawl_skipped("/inside/evaluation%2Fstats")
    assert is_crawl_skipped("/inside/professor/reports/900001/%64ownload")


def test_is_own_profile_matches_the_teacher_profile_exactly() -> None:
    # The teacher's own profile in every spelling a link may use: plain,
    # with a trailing slash, a query string, a fragment, percent-encoded.
    for path in (
        "/inside/profile",
        "/inside/profile/",
        "/inside/profile?x=1",
        "/inside/profile#contacts",
        "/inside/%70rofile",
        "https://pro.guap.ru/inside/profile",
    ):
        assert is_own_profile(path), path
    # Everything else is another page: a student's or a colleague's card,
    # a look-alike prefix, another case (routes are case-sensitive), any
    # other cabinet page — the guard keeps scanning those.
    for path in (
        "/inside/profile/900001",
        "/inside/profiles",
        "/inside/profile/edit",
        "/inside/Profile",
        "/inside/professor/tasks",
        "/inside",
    ):
        assert not is_own_profile(path), path
    # A path the URL parser rejects is not the profile: fail closed.
    assert not is_own_profile("https://example.com:abc/inside/profile")


def test_discover_routes_never_queues_files_and_unserved_sections(monkeypatch) -> None:
    # A crawl lists file links and the sections the server does not serve
    # (status 0) but never requests them: only ordinary pages are probed.
    monkeypatch.setattr("guap_teacher_mcp.discover.time.sleep", lambda _s: None)
    start_page = """
<html><body>
  <a href="/inside/professor/tasks">Задания</a>
  <a href="/inside/professor/tasks/abc123def456/download?w=1">Файл задания</a>
  <a href="/inside/professor/reports/900001/download">Скачать отчёт</a>
  <a href="/inside/professor/materials/28/900003/file">Материал</a>
  <a href="/inside/summary/28">Сводка ОП</a>
  <a href="/inside/evaluation/stats">Статистика оценок</a>
</body></html>
"""
    client = FakeClient({"/inside/profile": httpx.Response(200, text=start_page)})
    result = discover_routes(client, crawl=True, max_requests=10)

    assert [c["path"] for c in client.calls] == [
        "/inside/profile",
        "/inside/professor/tasks",
    ]
    statuses = {r["pattern"]: r["status"] for r in result["routes"]}
    assert statuses["/inside/professor/tasks"] == 404  # probed (unregistered)
    for seen_only in (
        "/inside/professor/tasks/abc123def456/download",
        "/inside/professor/reports/{id}/download",
        "/inside/professor/materials/{id}/{id}/file",
        "/inside/summary/{id}",
        "/inside/evaluation/stats",
    ):
        assert statuses[seen_only] == 0, seen_only
    assert result["requests_done"] == 2
    assert "never requested" in result["hint"]
