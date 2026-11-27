"""Offline tests for the HTML route-discovery helpers (no network)."""

import httpx

from fake_portal import FakeClient
from guap_teacher_mcp.discover import (
    discover_routes,
    extract_inside_links,
    extract_inside_links_labeled,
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
