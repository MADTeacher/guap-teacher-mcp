"""Offline tests for the write tools of server.py through the MCP dispatch.

Same harness as test_tools_read: every test drives a tool via the `call`
fixture against the FakeClient (`portal`), and page fixtures are reused
from test_pages (imported, never copied). The write tools follow one
pipeline (GET the form page -> overlay the caller's parameters -> POST ->
re-read), so each happy path pins the exact request sequence recorded in
portal.calls and, for the POST, the data keys that carry the change (CSRF
token, method override, overlaid fields) plus a couple of replayed
form fields to prove the whole form is submitted, not just the delta.
All ids and names are synthetic (900001..., Иванов И. И.); grade_report
tests pass mark/status/comment explicitly except the two that pin its
None-means-keep semantics.
"""

from __future__ import annotations

import re
from collections.abc import Callable

import httpx
import pytest
import test_pages as fx

from guap_teacher_mcp import pages

# Request targets derived from the imported fixtures through the parsers
# themselves, so the tests keep working if fixture ids are ever anonymized.
REPORT_ID = int(
    re.search(r'action="/inside/professor/reports/(\d+)"', fx.REPORT_EDIT_HTML).group(1)
)
REPORT_EDIT_PATH = f"/inside/professor/reports/{REPORT_ID}/edit"
REPORT_POST_PATH = f"/inside/professor/reports/{REPORT_ID}"

TASK_SHOW_PATH = "/inside/professor/tasks/900001/show"  # synthetic task id
TASK_EDIT_URL = pages.parse_task_card(fx.TASK_SHOW_HTML)["manage"]["edit_url"]
TASK_POST_ACTION = pages.parse_form_fields(
    fx.TASK_EDIT_HTML, pages.TASK_UPDATE_ACTION_RE
)["action"]

MATERIALS_CREATE_PATH = "/inside/professor/materials/create"
MATERIALS_POST_ACTION = pages.parse_form_fields(
    fx.MATERIALS_CREATE_HTML, pages.MATERIALS_STORE_ACTION_RE
)["action"]
MATERIAL_EDIT_PATH = "/inside/professor/materials/28/900001/edit"  # synthetic id
MATERIAL_POST_ACTION = pages.parse_form_fields(
    fx.MATERIAL_EDIT_HTML, pages.MATERIAL_UPDATE_ACTION_RE
)["action"]

NOTICE_POST_ACTION = pages.parse_form_fields(
    fx.NOTICE_CREATE_HTML, pages.NOTICE_STORE_ACTION_RE
)["action"]


def _materials_listing(name: str, material_id: int, semester: str) -> str:
    """Synthetic materials table whose single row carries exactly `name`."""
    return f"""
<html><body><table>
  <tr><th>Действия</th><th>Файл/Ссылка</th><th>Дисциплина</th><th>Название</th>
      <th>Группа</th><th>Видимость</th><th>Дата добавления</th></tr>
  <tr>
    <td><a href="/inside/professor/materials/{semester}/{material_id}/edit"></a></td>
    <td><a href="/storage/materials/{material_id}/file.pdf">file.pdf</a></td>
    <td><a href="/inside/subjects/900001">Тестовая дисциплина</a></td>
    <td>{name}</td><td>0001</td><td>видим</td>
    <td>01.12.2026 10:00:00</td>
  </tr>
</table></body></html>
"""


def _notices_listing(
    title: str, notice_id: int, semester: str, *, with_semester_select: bool = True
) -> str:
    """Synthetic notice list whose single row carries exactly `title`.

    `with_semester_select=False` drops the filter form, so the page has no
    default semester (the fallback branch of create_notice).
    """
    form = ""
    if with_semester_select:
        form = (
            '<form method="get" action="/inside/professor/notice/new">'
            '<select name="semester">'
            '<option value="28" selected>2026/2027 осенний</option>'
            "</select></form>"
        )
    return f"""
<html><body>{form}
<table>
  <tr><th>№</th><th>Заголовок</th><th>Название дисциплины</th><th>Группа</th>
      <th>Активность</th><th>Описание</th><th>Дата создания</th>
      <th>Время показа c</th><th>Время показа по</th><th>Действия</th></tr>
  <tr>
    <td>1</td><td>{title}</td>
    <td><a href="/inside/subjects/900001">Тестовая дисциплина</a></td>
    <td><a class="link" href="/inside/groups/900001/info">0001</a></td>
    <td class="text-center"><i title="Активно"></i></td>
    <td><span title="Текст объявления">Текст объявления</span></td>
    <td><span class="badge">01.12.2026</span></td>
    <td><span class="badge">10:00:00 01.12.2026</span></td>
    <td><span class="badge">18:00:00 15.12.2026</span></td>
    <td class="text-center">
        <a title="Показать" href="/inside/professor/notice/{notice_id}/{semester}"></a>
    </td>
  </tr>
</table></body></html>
"""


EMPTY_MATERIALS_LISTING = """
<html><body><table>
  <tr><th>Действия</th><th>Файл/Ссылка</th><th>Дисциплина</th><th>Название</th>
      <th>Группа</th><th>Видимость</th><th>Дата добавления</th></tr>
</table></body></html>
"""


EMPTY_NOTICES_LISTING = """
<html><body><table>
  <tr><th>№</th><th>Заголовок</th><th>Название дисциплины</th><th>Группа</th>
      <th>Активность</th><th>Описание</th><th>Дата создания</th>
      <th>Время показа c</th><th>Время показа по</th><th>Действия</th></tr>
</table></body></html>
"""


def _listing_changes_after_post(
    before_html: str, after_html: str
) -> Callable[[dict | None], httpx.Response]:
    """Listing route for the two reads of a create tool: the id snapshot
    (first GET) sees `before_html`, every later GET (after the POST) sees
    `after_html` — the row with the new id exists only after the POST."""
    gets = {"n": 0}

    def handler(params: dict | None) -> httpx.Response:
        gets["n"] += 1
        return httpx.Response(200, text=before_html if gets["n"] == 1 else after_html)

    return handler


# --- grade_report -----------------------------------------------------------


@pytest.mark.asyncio
async def test_grade_report_happy_path_posts_overlaid_form(call, portal) -> None:
    portal.routes[REPORT_EDIT_PATH] = httpx.Response(200, text=fx.REPORT_EDIT_HTML)
    portal.routes[REPORT_POST_PATH] = httpx.Response(302)
    result = await call(
        "grade_report",
        report_id=REPORT_ID,
        mark=8,
        status="принят",
        comment="Хорошо",
    )
    assert [(c["method"], c["path"]) for c in portal.calls] == [
        ("GET", REPORT_EDIT_PATH),
        ("POST", REPORT_POST_PATH),
        ("GET", REPORT_EDIT_PATH),
    ]
    assert portal.calls[0] == {
        "method": "GET",
        "path": REPORT_EDIT_PATH,
        "params": None,
        "readonly": True,
    }
    post = portal.calls[1]
    sent = post["data"]
    assert sent["token"] == "csrf-token-123"  # CSRF token replayed from the form
    assert sent["_method"] == "PATCH"  # Laravel method override
    assert sent["status"] == "2"  # 'принят' resolved to the option value
    assert sent["markPoint"] == "8"  # explicit mark stringified for the POST
    assert sent["profComment"] == "Хорошо"
    # Untouched form fields are replayed as-is (whole-form submit).
    assert sent["taskId"] == "191741"
    assert sent["student"] == "900002"
    assert post["files"] is None
    assert result["report_id"] == REPORT_ID
    assert result["submitted"] == {
        "status": "принят",
        "mark": 8,
        "mark_kept": False,
        "comment": "Хорошо",
    }
    # The re-read sees the same canned page: the status option label for '1'.
    assert result["after"] == {
        "status": "ожидает проверки",
        "markPoint": "0",
        "profComment": "",
    }
    assert result["redirect"] is None  # Response(302) carries no Location header


@pytest.mark.asyncio
async def test_grade_report_form_page_and_status_errors(call, portal) -> None:
    # Form page not 200 (unregistered route -> 404).
    result = await call(
        "grade_report", report_id=REPORT_ID, mark=8, status="принят", comment=""
    )
    assert result == {"error": "HTTP 404", "report_id": REPORT_ID}
    assert len(portal.calls) == 1

    # 200 page without the review form.
    portal.routes[REPORT_EDIT_PATH] = httpx.Response(
        200, text="<html><body>нет формы</body></html>"
    )
    result = await call(
        "grade_report", report_id=REPORT_ID, mark=8, status="принят", comment=""
    )
    assert result == {"error": "форма проверки отчёта не найдена", "report_id": REPORT_ID}
    assert len(portal.calls) == 2

    # Unknown status: nothing posted, known options listed back.
    portal.routes[REPORT_EDIT_PATH] = httpx.Response(200, text=fx.REPORT_EDIT_HTML)
    result = await call(
        "grade_report", report_id=REPORT_ID, mark=8, status="мусор", comment=""
    )
    assert result["error"] == "статус 'мусор' не найден"
    assert [o["value"] for o in result["status_options"]] == ["1", "2", "3"]
    assert len(portal.calls) == 3  # three edit-page GETs, no POST at all


@pytest.mark.asyncio
async def test_grade_report_post_failure_stops_before_reread(call, portal) -> None:
    portal.routes[REPORT_EDIT_PATH] = httpx.Response(200, text=fx.REPORT_EDIT_HTML)
    portal.routes[REPORT_POST_PATH] = httpx.Response(500, text="boom")
    result = await call(
        "grade_report", report_id=REPORT_ID, mark=8, status="принят", comment=""
    )
    assert result == {"error": "HTTP 500 при отправке формы", "report_id": REPORT_ID}
    assert len(portal.calls) == 2  # GET + failed POST, no re-read


@pytest.mark.asyncio
async def test_grade_report_rejects_negative_mark_before_any_request(call, portal) -> None:
    result = await call(
        "grade_report", report_id=900001, mark=-1, status="принят", comment=""
    )
    assert result == {"error": "mark должен быть целым неотрицательным числом"}
    assert portal.calls == []


@pytest.mark.asyncio
async def test_grade_report_without_arguments_changes_nothing(call, portal) -> None:
    # No parameter at all: nothing is requested, nothing changes.
    result = await call("grade_report", report_id=REPORT_ID)
    assert result == {
        "error": "укажите хотя бы один параметр: mark/status/comment"
    }
    assert portal.calls == []


@pytest.mark.asyncio
async def test_grade_report_keeps_status_and_comment_when_only_mark_given(
    call, portal
) -> None:
    # None means "keep" for status/comment too: only the mark is overlaid,
    # the form's current status and comment are replayed as-is.
    portal.routes[REPORT_EDIT_PATH] = httpx.Response(200, text=fx.REPORT_EDIT_HTML)
    portal.routes[REPORT_POST_PATH] = httpx.Response(302)
    result = await call("grade_report", report_id=REPORT_ID, mark=8)
    assert [(c["method"], c["path"]) for c in portal.calls] == [
        ("GET", REPORT_EDIT_PATH),
        ("POST", REPORT_POST_PATH),
        ("GET", REPORT_EDIT_PATH),
    ]
    sent = portal.calls[1]["data"]
    assert sent["markPoint"] == "8"  # the only overlaid field
    assert sent["status"] == "1"  # the form's current status replayed
    assert sent["profComment"] == ""  # the form's current comment replayed
    assert result["submitted"] == {
        "status": "ожидает проверки",  # label of the kept status value '1'
        "mark": 8,
        "mark_kept": False,
        "comment": "",  # current comment from the form
    }


# --- edit_task --------------------------------------------------------------


@pytest.mark.asyncio
async def test_edit_task_happy_path_overlays_task_form(call, portal) -> None:
    portal.routes[TASK_SHOW_PATH] = httpx.Response(200, text=fx.TASK_SHOW_HTML)
    portal.routes[TASK_EDIT_URL] = httpx.Response(200, text=fx.TASK_EDIT_HTML)
    portal.routes[TASK_POST_ACTION] = httpx.Response(302)
    result = await call(
        "edit_task",
        task_id=900001,
        deadline="31.12.2026",  # DD.MM.YYYY is normalized to the portal format
        visible=True,
        forbid_late=True,
        name="ЛР №2. Тестовое задание",
        max_ball=5,
    )
    assert [(c["method"], c["path"]) for c in portal.calls] == [
        ("GET", TASK_SHOW_PATH),
        ("GET", TASK_EDIT_URL),
        ("POST", TASK_POST_ACTION),
        ("GET", TASK_EDIT_URL),
    ]
    post = portal.calls[2]
    sent = dict(post["data"])
    assert sent["token"] == "csrf-1"  # CSRF token replayed from the form
    assert sent["name"] == "ЛР №2. Тестовое задание"  # overlaid
    assert sent["markpoint"] == "5"  # overlaid
    assert sent["harddeadline"] == "2026-12-31"  # normalized deadline
    assert sent["public"] == "on"  # visible=True
    assert sent["expulsionLine"] == "on"  # forbid_late=True
    # Untouched fields are replayed as-is.
    assert sent["semesters"] == "28"
    assert sent["description"] == "Описание задания"
    assert sent["reportRequired"] == "on"
    assert ("extensions[]", "pdf") in post["data"]
    assert post["files"] is None
    assert result["task_id"] == 900001
    assert result["submitted"] == {
        "deadline": "2026-12-31",
        "visible": True,
        "forbid_late": True,
        "name": "ЛР №2. Тестовое задание",
        "max_ball": 5,
    }
    # The re-read sees the same canned form, so `after` mirrors the fixture.
    assert result["after"] == {
        "deadline": "",
        "visible": True,
        "forbid_late": False,
        "name": "ЛР №1. Верстка виджетов",
        "max_ball": "10",
    }
    assert result["redirect"] is None  # Response(302) carries no Location header


@pytest.mark.asyncio
async def test_edit_task_validates_arguments_before_any_request(call, portal) -> None:
    nothing = await call("edit_task", task_id=900001)
    assert "укажите хотя бы один параметр" in nothing["error"]

    bad_deadline = await call(
        "edit_task", task_id=900001, deadline="2026/12/31", visible=True
    )
    assert "deadline должен быть" in bad_deadline["error"]

    blank_name = await call("edit_task", task_id=900001, name="   ")
    assert blank_name == {"error": "name не может быть пустым"}

    bad_ball = await call("edit_task", task_id=900001, max_ball=0)
    assert bad_ball == {"error": "max_ball должен быть целым числом не меньше 1"}
    assert portal.calls == []


@pytest.mark.asyncio
async def test_edit_task_errors_on_show_page_and_missing_edit_form(call, portal) -> None:
    # Show page not 200 (unregistered route -> 404).
    result = await call("edit_task", task_id=900001, visible=True)
    assert result == {"error": "HTTP 404", "task_id": 900001}
    assert len(portal.calls) == 1

    # Show page without an edit link.
    portal.routes[TASK_SHOW_PATH] = httpx.Response(
        200, text="<html><body>нет ссылки</body></html>"
    )
    result = await call("edit_task", task_id=900001, visible=True)
    assert result == {"error": "ссылка на редактирование не найдена", "task_id": 900001}
    assert len(portal.calls) == 2

    # Edit page found but without a form (HTTP 200).
    portal.routes[TASK_SHOW_PATH] = httpx.Response(200, text=fx.TASK_SHOW_HTML)
    portal.routes[TASK_EDIT_URL] = httpx.Response(
        200, text="<html><body>нет формы</body></html>"
    )
    result = await call("edit_task", task_id=900001, visible=True)
    assert result["error"] == "форма редактирования не найдена (HTTP 200)"
    assert result["task_id"] == 900001

    # Edit page not 200 (HTTP 404).
    portal.routes.pop(TASK_EDIT_URL)
    result = await call("edit_task", task_id=900001, visible=True)
    assert result["error"] == "форма редактирования не найдена (HTTP 404)"
    # Per phase: show | show | show+edit | show+edit; nothing posted.
    assert len(portal.calls) == 6


@pytest.mark.asyncio
async def test_edit_task_post_failure_stops_before_reread(call, portal) -> None:
    portal.routes[TASK_SHOW_PATH] = httpx.Response(200, text=fx.TASK_SHOW_HTML)
    portal.routes[TASK_EDIT_URL] = httpx.Response(200, text=fx.TASK_EDIT_HTML)
    portal.routes[TASK_POST_ACTION] = httpx.Response(500, text="boom")
    result = await call(
        "edit_task", task_id=900001, deadline="2026-12-31", visible=False
    )
    assert result == {"error": "HTTP 500 при отправке формы", "task_id": 900001}
    assert len(portal.calls) == 3  # show + edit + failed POST, no re-read
    # visible=False: the public checkbox is omitted, not sent as "off".
    assert "public" not in dict(portal.calls[2]["data"])


# --- create_material --------------------------------------------------------


@pytest.mark.asyncio
async def test_create_material_url_source_keeps_safe_defaults(call, portal) -> None:
    name = "Тестовый материал"
    url = "https://example.com/material"  # allowlisted host
    portal.routes[MATERIALS_CREATE_PATH] = httpx.Response(
        200, text=fx.MATERIALS_CREATE_HTML
    )
    portal.routes[MATERIALS_POST_ACTION] = httpx.Response(
        302, headers={"location": "/inside/professor/materials"}
    )
    # The id snapshot (before the POST) sees no such material; the row with
    # the new id 900042 exists only on the confirmation read after the POST.
    portal.routes["/inside/professor/materials"] = _listing_changes_after_post(
        EMPTY_MATERIALS_LISTING,
        _materials_listing(name, material_id=900042, semester="28"),
    )
    result = await call(
        "create_material",
        name=name,
        subject="900001",
        groups=["900002", "900003"],
        url=url,
        semester="28",
    )
    assert [(c["method"], c["path"]) for c in portal.calls] == [
        ("GET", MATERIALS_CREATE_PATH),
        ("GET", "/inside/professor/materials"),  # id snapshot before the POST
        ("POST", MATERIALS_POST_ACTION),
        ("GET", "/inside/professor/materials"),
    ]
    # The create form lives on a state-changing route: fetched explicitly
    # with readonly=False (the read-only boundary would refuse it), while
    # the snapshot and the confirmation listing stay read-only.
    assert portal.calls[0]["readonly"] is False
    assert portal.calls[1]["readonly"] is True
    assert portal.calls[3]["readonly"] is True
    post = portal.calls[2]
    sent = dict(post["data"])
    assert sent["token"] == "csrf-2"  # CSRF token from the create form
    assert sent["name"] == name
    assert sent["semesters"] == "28"
    assert sent["url"] == url
    assert ("subjects[]", "900001") in post["data"]
    assert ("groups[]", "900002") in post["data"]
    assert ("groups[]", "900003") in post["data"]
    # Safe defaults: neither checkbox is submitted (hidden from students,
    # no mail notification).
    assert "isPublic" not in sent
    assert "isNeedNotification" not in sent
    assert post["files"] is None
    listing = portal.calls[3]
    assert listing["params"] == {"text": name, "perPage": 25, "semester": "28"}
    # The snapshot asks for exactly the same filters as the confirmation read.
    assert portal.calls[1]["params"] == listing["params"]
    assert result["created"] is True  # 900042 was not in the snapshot
    assert result["same_name_before"] == 0
    assert "warning" not in result
    assert result["material"]["name"] == name
    assert result["material"]["material_id"] == 900042
    assert set(result["material"]) == {
        "material_id",
        "edit_url",
        "name",
        "file_text",
        "file_url",
        "subject",
        "subject_id",
        "groups",
        "visible",
        "added_at",
    }
    assert result["http_status"] == 302
    assert result["redirect"] == "/inside/professor/materials"
    assert result["submitted"] == {
        "name": name,
        "subject": "900001",
        "groups": ["900002", "900003"],
        "semester": "28",
        "visible": False,
        "notify": False,
        "source": url,
    }


@pytest.mark.asyncio
async def test_create_material_file_upload_with_visible_and_notify(
    call, portal, tmp_path
) -> None:
    name = "Тестовый файл"
    source = tmp_path / "lekciya_900001.pdf"
    payload = b"%PDF-1.4 test"
    source.write_bytes(payload)
    portal.routes[MATERIALS_CREATE_PATH] = httpx.Response(
        200, text=fx.MATERIALS_CREATE_HTML
    )
    portal.routes[MATERIALS_POST_ACTION] = httpx.Response(302)
    portal.routes["/inside/professor/materials"] = _listing_changes_after_post(
        EMPTY_MATERIALS_LISTING,
        _materials_listing(name, material_id=900042, semester="28"),
    )
    result = await call(
        "create_material",
        name=name,
        subject="900001",
        groups=["900002"],
        file_path=str(source),
        visible=True,
        notify=True,
    )
    post = portal.calls[2]
    assert post["files"] == {"file": ("lekciya_900001.pdf", payload)}
    sent = dict(post["data"])
    assert sent["isPublic"] == "on"  # visible=True
    assert sent["isNeedNotification"] == "on"  # notify=True
    assert sent["semesters"] == "28"  # default semester taken from the form
    assert sent["url"] == ""  # no url for a file upload
    # The snapshot and the confirmation search run in the semester we posted to.
    expected_params = {"text": name, "perPage": 25, "semester": "28"}
    assert portal.calls[1]["params"] == expected_params
    assert portal.calls[3]["params"] == expected_params
    assert result["created"] is True
    assert result["same_name_before"] == 0
    assert result["submitted"]["source"] == "lekciya_900001.pdf"


@pytest.mark.asyncio
async def test_create_material_validates_source_before_any_request(
    call, portal, tmp_path
) -> None:
    both = await call(
        "create_material",
        name="n",
        subject="900001",
        groups=["900002"],
        file_path=str(tmp_path / "f.pdf"),
        url="https://example.com/f",
    )
    assert "ровно один источник" in both["error"]

    neither = await call(
        "create_material", name="n", subject="900001", groups=["900002"]
    )
    assert "ровно один источник" in neither["error"]

    absent = await call(
        "create_material",
        name="n",
        subject="900001",
        groups=["900002"],
        file_path=str(tmp_path / "absent.pdf"),
    )
    assert absent == {"error": f"файл не найден: {tmp_path / 'absent.pdf'}"}
    assert portal.calls == []


@pytest.mark.asyncio
async def test_create_material_form_page_and_post_errors(call, portal) -> None:
    # Create page not 200 -> form not found (unregistered route -> 404).
    result = await call(
        "create_material",
        name="Тестовый материал",
        subject="900001",
        groups=["900002"],
        url="https://example.com/m",
    )
    assert result == {"error": "форма создания материала не найдена (HTTP 404)"}
    assert len(portal.calls) == 1

    # POST rejected -> no confirmation listing (the id snapshot precedes it).
    portal.routes[MATERIALS_CREATE_PATH] = httpx.Response(
        200, text=fx.MATERIALS_CREATE_HTML
    )
    portal.routes[MATERIALS_POST_ACTION] = httpx.Response(500, text="boom")
    portal.routes["/inside/professor/materials"] = httpx.Response(
        200, text=EMPTY_MATERIALS_LISTING
    )
    result = await call(
        "create_material",
        name="Тестовый материал",
        subject="900001",
        groups=["900002"],
        url="https://example.com/m",
    )
    assert result["error"] == "HTTP 500 при отправке формы"
    # Phase 1 left one GET; this phase adds create page + snapshot + failed
    # POST, no confirmation listing.
    assert len(portal.calls) == 4


# --- edit_material ----------------------------------------------------------


@pytest.mark.asyncio
async def test_edit_material_toggles_visibility_without_notification(call, portal) -> None:
    portal.routes[MATERIAL_EDIT_PATH] = httpx.Response(200, text=fx.MATERIAL_EDIT_HTML)
    portal.routes[MATERIAL_POST_ACTION] = httpx.Response(302)
    result = await call(
        "edit_material", material_id=900001, visible=False, semester="28"
    )
    assert [(c["method"], c["path"]) for c in portal.calls] == [
        ("GET", MATERIAL_EDIT_PATH),
        ("POST", MATERIAL_POST_ACTION),
        ("GET", MATERIAL_EDIT_PATH),
    ]
    post = portal.calls[1]
    sent = dict(post["data"])
    assert sent["token"] == "csrf-3"  # CSRF token replayed from the form
    # visible=False: isPublic is omitted (an absent checkbox is off for Laravel).
    assert "isPublic" not in sent
    # isNeedNotification is never re-sent, so re-saving never re-mails students.
    assert "isNeedNotification" not in sent
    # Untouched fields are replayed as-is.
    assert sent["name"] == "Учебные материалы"
    assert sent["semesters"] == "28"
    assert post["files"] is None
    assert result == {
        "material_id": 900001,
        "submitted": {"visible": False, "semester": "28"},
        "after": {"visible": True},  # the canned form still shows it checked
    }

    # visible=True goes as the browser checkbox value.
    portal.calls.clear()
    await call("edit_material", material_id=900001, visible=True, semester="28")
    assert dict(portal.calls[1]["data"])["isPublic"] == "on"


@pytest.mark.asyncio
async def test_edit_material_resolves_semester_from_create_page(call, portal) -> None:
    portal.routes[MATERIALS_CREATE_PATH] = httpx.Response(
        200, text=fx.MATERIALS_CREATE_HTML
    )
    portal.routes[MATERIAL_EDIT_PATH] = httpx.Response(200, text=fx.MATERIAL_EDIT_HTML)
    portal.routes[MATERIAL_POST_ACTION] = httpx.Response(302)
    result = await call("edit_material", material_id=900001, visible=True)
    assert [c["path"] for c in portal.calls] == [
        MATERIALS_CREATE_PATH,  # default semester lookup
        MATERIAL_EDIT_PATH,
        MATERIAL_POST_ACTION,
        MATERIAL_EDIT_PATH,
    ]
    # The create form page is fetched with readonly=False; the edit pages
    # (/edit) are not state-changing and stay read-only.
    assert portal.calls[0]["readonly"] is False
    assert portal.calls[1]["readonly"] is True
    assert result["submitted"] == {"visible": True, "semester": "28"}


@pytest.mark.asyncio
async def test_edit_material_form_and_post_errors(call, portal) -> None:
    # Default semester undeterminable (create page without a semester select).
    portal.routes[MATERIALS_CREATE_PATH] = httpx.Response(
        200, text="<html><body>пусто</body></html>"
    )
    result = await call("edit_material", material_id=900001, visible=True)
    assert result == {
        "error": "не удалось определить семестр; передайте semester явно",
        "material_id": 900001,
    }
    assert len(portal.calls) == 1

    # Edit form not found (unregistered route -> 404), explicit semester.
    result = await call(
        "edit_material", material_id=900001, visible=True, semester="28"
    )
    assert result == {
        "error": "форма правки материала не найдена (HTTP 404)",
        "material_id": 900001,
        "edit_url": MATERIAL_EDIT_PATH,
    }
    assert len(portal.calls) == 2

    # POST rejected -> no re-read.
    portal.routes[MATERIAL_EDIT_PATH] = httpx.Response(200, text=fx.MATERIAL_EDIT_HTML)
    portal.routes[MATERIAL_POST_ACTION] = httpx.Response(500, text="boom")
    result = await call(
        "edit_material", material_id=900001, visible=True, semester="28"
    )
    assert result == {"error": "HTTP 500 при отправке формы", "material_id": 900001}
    assert len(portal.calls) == 4  # edit + failed POST, no re-read


# --- create_notice ----------------------------------------------------------


@pytest.mark.asyncio
async def test_create_notice_happy_path_posts_form_fields(call, portal) -> None:
    title = "Тестовое объявление"
    descr = "Текст тестового объявления"
    portal.routes["/inside/professor/notice/create/28"] = httpx.Response(
        200, text=fx.NOTICE_CREATE_HTML
    )
    portal.routes[NOTICE_POST_ACTION] = httpx.Response(
        302, headers={"location": "/inside/professor/notice/new"}
    )
    # The id snapshot (before the POST) sees no such notice; the row with
    # the new id 900003 exists only on the confirmation read after the POST.
    portal.routes["/inside/professor/notice/new"] = _listing_changes_after_post(
        EMPTY_NOTICES_LISTING,
        _notices_listing(title, notice_id=900003, semester="28"),
    )
    result = await call(
        "create_notice",
        title=title,
        descr=descr,
        subjects=["900001"],
        groups=["900002"],
        notice_type="danger",
        start="2026-12-01T10:00",
        end="15.12.2026 18:00",  # DD.MM.YYYY HH:MM is normalized
        semester="28",
    )
    assert [(c["method"], c["path"]) for c in portal.calls] == [
        ("GET", "/inside/professor/notice/create/28"),
        ("GET", "/inside/professor/notice/new"),  # id snapshot before the POST
        ("POST", NOTICE_POST_ACTION),
        ("GET", "/inside/professor/notice/new"),
    ]
    # The create form is fetched with readonly=False; the snapshot and the
    # confirmation listing (/notice/new) stay read-only.
    assert portal.calls[0]["readonly"] is False
    assert portal.calls[1]["readonly"] is True
    assert portal.calls[3]["readonly"] is True
    post = portal.calls[2]
    sent = dict(post["data"])
    assert sent["token"] == "csrf-4"  # CSRF token from the create form
    assert sent["semester"] == "28"
    assert sent["title"] == title
    assert sent["descr"] == descr
    assert sent["type"] == "danger"
    assert sent["startDatetime"] == "2026-12-01T10:00"  # datetime-local format kept
    assert sent["endDatetime"] == "2026-12-15T18:00"  # normalized
    assert ("idepc[]", "900001") in post["data"]
    assert ("grid[]", "900002") in post["data"]
    assert post["files"] is None
    assert portal.calls[3]["params"] == {"text": title, "semester": "28"}
    # The snapshot asks for exactly the same filters as the confirmation read.
    assert portal.calls[1]["params"] == portal.calls[3]["params"]
    assert result["created"] is True  # 900003 was not in the snapshot
    assert result["same_name_before"] == 0
    assert "warning" not in result
    assert result["notice"]["notice_id"] == 900003
    assert result["notice"]["title"] == title
    assert set(result["notice"]) == {
        "notice_id",
        "title",
        "subject",
        "subject_id",
        "groups",
        "active",
        "description",
        "created_at",
        "show_from",
        "show_until",
        "actions",
    }
    assert result["http_status"] == 302
    assert result["redirect"] == "/inside/professor/notice/new"
    assert result["submitted"] == {
        "title": title,
        "descr": descr,
        "subjects": ["900001"],
        "groups": ["900002"],
        "type": {"value": "danger", "label": "Важное"},
        "start": "2026-12-01T10:00",
        "end": "2026-12-15T18:00",
        "semester": "28",
        "file": None,
    }


@pytest.mark.asyncio
async def test_create_notice_falls_back_to_default_semester_and_first_type(
    call, portal
) -> None:
    title = "Тестовое объявление"
    portal.routes["/inside/professor/notice/create/28"] = httpx.Response(
        200, text=fx.NOTICE_CREATE_HTML
    )
    portal.routes[NOTICE_POST_ACTION] = httpx.Response(302)
    # The confirmation listing serves unrelated rows: nothing matches the title.
    portal.routes["/inside/professor/notice/new"] = httpx.Response(
        200, text=fx.NOTICE_LIST_HTML
    )
    result = await call(
        "create_notice",
        title=title,
        descr="",
        subjects=["900001"],
        groups=["900002"],
    )
    assert [(c["method"], c["path"]) for c in portal.calls] == [
        ("GET", "/inside/professor/notice/create"),  # plain page -> 404
        ("GET", "/inside/professor/notice/new"),  # default semester lookup
        ("GET", "/inside/professor/notice/create/28"),  # retry with it
        ("GET", "/inside/professor/notice/new"),  # id snapshot (with params)
        ("POST", NOTICE_POST_ACTION),
        ("GET", "/inside/professor/notice/new"),  # confirmation (with params)
    ]
    # Both create-form fetches use readonly=False; the lookups stay read-only.
    assert portal.calls[0]["readonly"] is False
    assert portal.calls[1]["readonly"] is True
    assert portal.calls[2]["readonly"] is False
    assert portal.calls[3]["readonly"] is True
    assert portal.calls[5]["readonly"] is True
    assert portal.calls[-1]["params"] == {"text": title, "semester": "28"}
    assert portal.calls[3]["params"] == portal.calls[-1]["params"]
    # notice_type=None mirrors the browser: the first <option> is submitted.
    assert dict(portal.calls[4]["data"])["type"] == "info"
    assert result["created"] is False
    assert result["same_name_before"] == 0
    assert result["notice"] is None
    assert result["http_status"] == 302


@pytest.mark.asyncio
async def test_create_notice_default_type_comes_from_the_form(call, portal) -> None:
    title = "Тестовое объявление"
    portal.routes["/inside/professor/notice/create/28"] = httpx.Response(
        200, text=fx.NOTICE_CREATE_HTML
    )
    portal.routes[NOTICE_POST_ACTION] = httpx.Response(302)
    portal.routes["/inside/professor/notice/new"] = httpx.Response(
        200, text=EMPTY_NOTICES_LISTING
    )
    result = await call(
        "create_notice",
        title=title,
        descr="",
        subjects=["900001"],
        groups=["900002"],
        semester="28",
    )
    # notice_type=None submits what the form itself carries: the parser
    # already mirrors the browser (a select without a marked option submits
    # its first option). The reported type keeps the option-dict shape the
    # explicit path uses, resolved against the form's own options.
    post = portal.calls[-2]
    assert dict(post["data"])["type"] == "info"
    assert result["submitted"]["type"] == {"value": "info", "label": "Информация"}
    assert result["created"] is False


@pytest.mark.asyncio
async def test_create_notice_form_without_type_select_falls_back(
    call, portal
) -> None:
    # A create form without a type select carries no type value at all:
    # the first known type is posted (never an empty type) and reported
    # with the same option-dict shape.
    title = "Тестовое объявление"
    portal.routes["/inside/professor/notice/create/28"] = httpx.Response(
        200,
        text="""
<html><body>
<form method="post" action="/inside/professor/notice/" enctype="multipart/form-data">
  <input type="hidden" name="token" value="csrf-9"/>
  <input type="hidden" name="semester" value="28"/>
</form>
</body></html>
""",
    )
    portal.routes[NOTICE_POST_ACTION] = httpx.Response(302)
    portal.routes["/inside/professor/notice/new"] = httpx.Response(
        200, text=EMPTY_NOTICES_LISTING
    )
    result = await call(
        "create_notice",
        title=title,
        descr="",
        subjects=["900001"],
        groups=["900002"],
        semester="28",
    )
    post = portal.calls[-2]
    assert dict(post["data"])["type"] == "info"
    assert result["submitted"]["type"] == {"value": "info", "label": "Информация"}


@pytest.mark.asyncio
async def test_create_notice_validates_datetimes_before_any_request(call, portal) -> None:
    bad_start = await call(
        "create_notice",
        title="t",
        descr="",
        subjects=["900001"],
        groups=["900002"],
        start="01/12/2026 10:00",
    )
    assert "start должен быть" in bad_start["error"]

    bad_end = await call(
        "create_notice",
        title="t",
        descr="",
        subjects=["900001"],
        groups=["900002"],
        end="31.12.2026T18:00",
    )
    assert "end должен быть" in bad_end["error"]
    assert portal.calls == []


@pytest.mark.asyncio
async def test_create_notice_rejects_unreadable_file_before_any_request(
    call, portal, tmp_path
) -> None:
    # An attachment the helper cannot read stops the tool with the upload
    # error answer; nothing is requested, nothing is posted.
    absent = tmp_path / "absent.pdf"
    result = await call(
        "create_notice",
        title="Тестовое объявление",
        descr="",
        subjects=["900001"],
        groups=["900002"],
        semester="28",
        file_path=str(absent),
    )
    assert result == {"error": f"файл не найден: {absent}"}
    assert portal.calls == []


@pytest.mark.asyncio
async def test_create_notice_uploads_attachment_as_multipart(
    call, portal, tmp_path
) -> None:
    title = "Тестовое объявление"
    source = tmp_path / "prilozhenie_900001.pdf"
    payload = b"%PDF-1.4 test attachment"
    source.write_bytes(payload)
    portal.routes["/inside/professor/notice/create/28"] = httpx.Response(
        200, text=fx.NOTICE_CREATE_HTML
    )
    portal.routes[NOTICE_POST_ACTION] = httpx.Response(302)
    portal.routes["/inside/professor/notice/new"] = _listing_changes_after_post(
        EMPTY_NOTICES_LISTING,
        _notices_listing(title, notice_id=900003, semester="28"),
    )
    result = await call(
        "create_notice",
        title=title,
        descr="",
        subjects=["900001"],
        groups=["900002"],
        semester="28",
        file_path=str(source),
    )
    post = portal.calls[-2]
    assert post["files"] == {"upload": ("prilozhenie_900001.pdf", payload)}
    assert result["created"] is True
    assert result["notice"]["notice_id"] == 900003
    assert result["submitted"]["file"] == "prilozhenie_900001.pdf"


@pytest.mark.asyncio
async def test_create_notice_form_and_post_errors(call, portal) -> None:
    # Unknown type: nothing posted, the form's options are listed back.
    portal.routes["/inside/professor/notice/create/28"] = httpx.Response(
        200, text=fx.NOTICE_CREATE_HTML
    )
    result = await call(
        "create_notice",
        title="t",
        descr="",
        subjects=["900001"],
        groups=["900002"],
        notice_type="мусор",
        semester="28",
    )
    assert result["error"] == "тип 'мусор' не найден"
    assert [o["value"] for o in result["type_options"]] == [
        "info",
        "danger",
        "warning",
        "succes",
    ]
    assert len(portal.calls) == 1

    # No semester, create page 404, and no default semester in the listing.
    portal.routes["/inside/professor/notice/new"] = httpx.Response(
        200,
        text=_notices_listing(
            "Другое объявление", notice_id=900003, semester="28",
            with_semester_select=False,
        ),
    )
    result = await call(
        "create_notice", title="t", descr="", subjects=["900001"], groups=["900002"]
    )
    assert result["error"] == (
        "форма создания объявления не найдена (HTTP 404); передайте semester явно"
    )
    assert len(portal.calls) == 3  # create + lookup; retry skipped (no default)

    # POST rejected -> no confirmation listing (the id snapshot precedes it).
    portal.calls.clear()
    portal.routes[NOTICE_POST_ACTION] = httpx.Response(500, text="boom")
    result = await call(
        "create_notice",
        title="t",
        descr="",
        subjects=["900001"],
        groups=["900002"],
        semester="28",
    )
    assert result["error"] == "HTTP 500 при отправке формы"
    assert len(portal.calls) == 3  # create page + snapshot + failed POST


# --- truthful `created`, same-name warning, redirect on success -------------
#
# A Laravel validation error answers with the same 302 as success, and a
# same-named row may already exist (retry after a timeout), so a creation
# is confirmed only by a row whose id was absent from the pre-POST snapshot
# of the same filtered list; the redirect address is reported on success.


@pytest.mark.asyncio
async def test_create_material_created_false_when_name_existed_and_portal_rejected(
    call, portal
) -> None:
    name = "Тестовый материал"
    # The list is unchanged: the only same-named row (900042) predates the
    # POST, and the portal rejected the form with a plain 302.
    listing = httpx.Response(
        200, text=_materials_listing(name, material_id=900042, semester="28")
    )
    portal.routes[MATERIALS_CREATE_PATH] = httpx.Response(
        200, text=fx.MATERIALS_CREATE_HTML
    )
    portal.routes["/inside/professor/materials"] = listing
    portal.routes[MATERIALS_POST_ACTION] = httpx.Response(
        302, headers={"location": "/inside/professor/materials/create"}
    )
    result = await call(
        "create_material",
        name=name,
        subject="900001",
        groups=["900002"],
        url="https://example.com/m",
        semester="28",
    )
    assert [(c["method"], c["path"]) for c in portal.calls] == [
        ("GET", MATERIALS_CREATE_PATH),
        ("GET", "/inside/professor/materials"),  # id snapshot before the POST
        ("POST", MATERIALS_POST_ACTION),
        ("GET", "/inside/professor/materials"),
    ]
    assert result["created"] is False  # 900042 was already in the snapshot
    assert result["material"] is None
    assert result["same_name_before"] == 1
    assert "дубликат" in result["warning"]
    assert result["http_status"] == 302
    assert result["redirect"] == "/inside/professor/materials/create"


@pytest.mark.asyncio
async def test_create_material_created_true_only_for_a_new_id(call, portal) -> None:
    name = "Тестовый материал"
    portal.routes[MATERIALS_CREATE_PATH] = httpx.Response(
        200, text=fx.MATERIALS_CREATE_HTML
    )
    portal.routes[MATERIALS_POST_ACTION] = httpx.Response(
        302, headers={"location": "/inside/professor/materials"}
    )
    # The snapshot is empty; the row with the new id 900043 appears after
    # the POST.
    portal.routes["/inside/professor/materials"] = _listing_changes_after_post(
        EMPTY_MATERIALS_LISTING,
        _materials_listing(name, material_id=900043, semester="28"),
    )
    result = await call(
        "create_material",
        name=name,
        subject="900001",
        groups=["900002"],
        url="https://example.com/m",
        semester="28",
    )
    assert result["created"] is True  # 900043 was not in the snapshot
    assert result["material"]["material_id"] == 900043
    assert result["same_name_before"] == 0
    assert "warning" not in result
    assert result["redirect"] == "/inside/professor/materials"


@pytest.mark.asyncio
async def test_create_notice_duplicate_after_retry_created_with_warning(
    call, portal
) -> None:
    title = "Тестовое объявление"
    # A retry after a timeout: the snapshot already holds the first attempt
    # (900003), the POST goes through and creates the duplicate 900044.
    first_row = _notices_listing(title, notice_id=900003, semester="28")

    def two_rows(notice_id: int) -> str:
        return f"""
<html><body><table>
  <tr><th>№</th><th>Заголовок</th><th>Название дисциплины</th><th>Группа</th>
      <th>Активность</th><th>Описание</th><th>Дата создания</th>
      <th>Время показа c</th><th>Время показа по</th><th>Действия</th></tr>
  <tr>
    <td>1</td><td>{title}</td>
    <td><a href="/inside/subjects/900001">Тестовая дисциплина</a></td>
    <td><a class="link" href="/inside/groups/900001/info">0001</a></td>
    <td class="text-center"><i title="Активно"></i></td>
    <td><span title="Текст объявления">Текст объявления</span></td>
    <td><span class="badge">01.12.2026</span></td>
    <td><span class="badge">10:00:00 01.12.2026</span></td>
    <td><span class="badge">18:00:00 15.12.2026</span></td>
    <td class="text-center">
        <a title="Показать" href="/inside/professor/notice/900003/28"></a>
    </td>
  </tr>
  <tr>
    <td>2</td><td>{title}</td>
    <td><a href="/inside/subjects/900001">Тестовая дисциплина</a></td>
    <td><a class="link" href="/inside/groups/900001/info">0001</a></td>
    <td class="text-center"><i title="Активно"></i></td>
    <td><span title="Текст объявления">Текст объявления</span></td>
    <td><span class="badge">02.12.2026</span></td>
    <td><span class="badge">10:00:00 02.12.2026</span></td>
    <td><span class="badge">18:00:00 16.12.2026</span></td>
    <td class="text-center">
        <a title="Показать" href="/inside/professor/notice/{notice_id}/28"></a>
    </td>
  </tr>
</table></body></html>
"""

    portal.routes["/inside/professor/notice/create/28"] = httpx.Response(
        200, text=fx.NOTICE_CREATE_HTML
    )
    portal.routes[NOTICE_POST_ACTION] = httpx.Response(
        302, headers={"location": "/inside/professor/notice/new"}
    )
    portal.routes["/inside/professor/notice/new"] = _listing_changes_after_post(
        first_row, two_rows(notice_id=900044)
    )
    result = await call(
        "create_notice",
        title=title,
        descr="",
        subjects=["900001"],
        groups=["900002"],
        semester="28",
    )
    assert [(c["method"], c["path"]) for c in portal.calls] == [
        ("GET", "/inside/professor/notice/create/28"),
        ("GET", "/inside/professor/notice/new"),  # id snapshot before the POST
        ("POST", NOTICE_POST_ACTION),
        ("GET", "/inside/professor/notice/new"),
    ]
    assert result["created"] is True  # 900044 was not in the snapshot
    assert result["notice"]["notice_id"] == 900044  # the first new row
    assert result["same_name_before"] == 1
    assert "дубликат" in result["warning"]
    assert result["redirect"] == "/inside/professor/notice/new"


@pytest.mark.asyncio
async def test_grade_report_success_result_carries_redirect(call, portal) -> None:
    portal.routes[REPORT_EDIT_PATH] = httpx.Response(200, text=fx.REPORT_EDIT_HTML)
    portal.routes[REPORT_POST_PATH] = httpx.Response(
        302, headers={"location": "/inside/professor/reports"}
    )
    result = await call(
        "grade_report", report_id=REPORT_ID, mark=8, status="принят", comment=""
    )
    assert "error" not in result  # success shape
    assert result["redirect"] == "/inside/professor/reports"


@pytest.mark.asyncio
async def test_edit_task_success_result_carries_redirect(call, portal) -> None:
    portal.routes[TASK_SHOW_PATH] = httpx.Response(200, text=fx.TASK_SHOW_HTML)
    portal.routes[TASK_EDIT_URL] = httpx.Response(200, text=fx.TASK_EDIT_HTML)
    portal.routes[TASK_POST_ACTION] = httpx.Response(
        302, headers={"location": "/inside/professor/tasks"}
    )
    result = await call("edit_task", task_id=900001, visible=True)
    assert result["redirect"] == "/inside/professor/tasks"
