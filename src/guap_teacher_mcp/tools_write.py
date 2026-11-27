"""Write tools of the MCP server (portal-mutating, teacher consent required).

Plain functions registered by server.create_server() through the module's
TOOLS list; shared plumbing is reached as ``common.<name>``, form parsing
stays in pages.py. The form-editing tools (edit_task, edit_material) run
their submissions through submit_form; grade_report and the two create
tools keep their own copies — their page fetching, payload shape and
pre-POST snapshot/confirmation do not fit the shared pipeline without
bending it (F19).
"""

from __future__ import annotations

from typing import NamedTuple, Optional

from httpx import Response

from . import common, pages


class _Submitted(NamedTuple):
    """The pieces a submit_form run hands back to its tool.

    page — the form-page GET; form — the form parsed from it ({} when the
    page carried none, in which case nothing was posted); response — the
    POST (None when the form was missing); after — the re-read form (None
    when the POST failed or the form was missing).
    """

    page: Response
    form: dict
    response: Response | None
    after: dict | None


def submit_form(client, action_re, overlay, files, page_url):
    """The five-step pipeline shared by the form-editing write tools (F19):
    take the form, overlay the parameters, POST it, re-read the page and
    hand the pieces back for the tool's answer.

    The form page is fetched from page_url (a plain read-only GET) and
    parsed with pages.parse_form_fields by action_re; overlay(form) builds
    the payload from the parsed form; files carries a multipart upload
    (both current callers submit plain forms and pass None). A missing
    form stops before the POST and a failed POST (anything but 200/302)
    stops before the re-read — the tool recognizes both from _Submitted
    and returns its own error payload (its ids, its wording).
    """
    page = client.authenticated_get(page_url)
    form = common._form_from_response(page, pages.parse_form_fields, action_re)
    if not form:
        return _Submitted(page, form, None, None)
    response = client.post_form(form["action"], overlay(form))
    if response.status_code not in (200, 302):
        return _Submitted(page, form, response, None)
    check = client.authenticated_get(page_url)
    after = common._form_from_response(check, pages.parse_form_fields, action_re)
    return _Submitted(page, form, response, after)


def _listing_rows(client, list_path, params, parse, rows_key):
    """One filtered listing of a create tool: the pre-POST snapshot and
    the post-POST confirmation read the same filtered list (F19 folds the
    duplicated GET + parse)."""
    listing = client.authenticated_get(list_path, params=params)
    return parse(listing.text, filters=[]).get(rows_key, [])


@common.tool_errors
def grade_report(
    report_id: int,
    mark: Optional[int] = None,
    status: Optional[str] = None,
    comment: Optional[str] = None,
) -> str:
    """Проверить отчёт студента: поставить балл, статус и комментарий.

    Инструмент, изменяющий данные на портале (POST, добавлен по явному
    запросу владельца репозитория). Сначала GET
    /inside/professor/reports/{id}/edit — берёт свежий CSRF-токен и текущие
    поля формы, затем отправляется PATCH (POST с _method=PATCH) на
    /inside/professor/reports/{id}: форма отправляется целиком, обновляются
    только переданные параметры (status, markPoint, profComment). После
    отправки страница перечитывается, и в ответе возвращается фактическое
    новое состояние отчёта; submitted.status/submitted.comment показывают,
    что именно отправлено (новое значение или текущее из формы).
    redirect — адрес Location ответа на POST (диагностика по редиректу;
    приходит и при успехе).

    Вызов без mark/status/comment — ошибка («укажите хотя бы один
    параметр»), ничего на портал не отправляется.

    Args:
        report_id: id отчёта (из list_reports).
        mark: балл (markPoint), целое от 0 до максимума задания;
            None — не менять (отправляется текущий балл из формы,
            в ответе mark_kept=true).
        status: новый статус — числовое значение или подпись из выпадающего
            списка (например 'принят'); None — не менять (отправляется
            текущий статус из формы); при ошибке возвращаются варианты.
        comment: комментарий преподавателя (profComment); None — не менять
            (отправляется текущий комментарий из формы); '' — очистить.
    """
    if mark is None and status is None and comment is None:
        return common._dump({"error": "укажите хотя бы один параметр: mark/status/comment"})
    if mark is not None and mark < 0:
        return common._dump({"error": "mark должен быть целым неотрицательным числом"})

    with common._authed_client() as client:
        edit = client.authenticated_get(f"/inside/professor/reports/{report_id}/edit")
        if edit.status_code != 200:
            return common._dump(
                {"error": f"HTTP {edit.status_code}", "report_id": report_id}
            )
        form = pages.parse_report_review_form(edit.text, report_id)
        if not form["fields"] or "token" not in form["fields"]:
            return common._dump(
                {"error": "форма проверки отчёта не найдена", "report_id": report_id}
            )

        if status is not None:
            resolved = pages.resolve_report_status(
                status, form["status_options"] or None
            )
            if resolved is None:
                return common._dump(
                    {
                        "error": f"статус '{status}' не найден",
                        "status_options": form["status_options"]
                        or pages.KNOWN_REPORT_STATUSES,
                    }
                )
            status_sent = resolved["label"]
            status_value: object = resolved["value"]
        else:
            # status=None: the form's current status is re-sent as is (the
            # whole form is submitted anyway).
            status_value = form["fields"].get("status", "")
            labels = {o["value"]: o["label"] for o in form["status_options"]}
            status_sent = labels.get(str(status_value), status_value)

        mark_point, mark_kept = pages.resolve_report_mark(
            mark, form["fields"].get("markPoint")
        )
        # None parameters keep the form's current values (dict(form["fields"])
        # already carries them); only the given ones are overlaid.
        data = dict(form["fields"])
        data["status"] = status_value
        if mark_point is not None:
            data["markPoint"] = mark_point
        if comment is not None:
            data["profComment"] = comment
        comment_sent = form["fields"].get("profComment", "") if comment is None else comment
        response = client.post_form(f"/inside/professor/reports/{report_id}", data)
        if response.status_code not in (200, 302):
            return common._dump(
                {
                    "error": f"HTTP {response.status_code} при отправке формы",
                    "report_id": report_id,
                }
            )

        # Re-read the card and report the actual state after the submit.
        check = client.authenticated_get(f"/inside/professor/reports/{report_id}/edit")
        after = common._form_from_response(check, pages.parse_report_review_form, report_id)
        # parse_report_review_form always carries both keys on a 200 page;
        # the defaults only fill the {} a non-200 re-read leaves behind.
        after.setdefault("fields", {})
        after.setdefault("status_options", [])
        check_label = dict(
            (o["value"], o["label"]) for o in after["status_options"]
        ).get(after["fields"].get("status", ""), None)

    return common._dump(
        {
            "report_id": report_id,
            "redirect": response.headers.get("location"),
            "submitted": {
                "status": status_sent,
                "mark": common._display_mark(mark_point),
                "mark_kept": mark_kept,
                "comment": comment_sent,
            },
            "after": {
                "status": check_label or after["fields"].get("status"),
                "markPoint": after["fields"].get("markPoint"),
                "profComment": after["fields"].get("profComment"),
            },
        }
    )


@common.tool_errors
def edit_task(
    task_id: int,
    deadline: Optional[str] = None,
    visible: Optional[bool] = None,
    forbid_late: Optional[bool] = None,
    name: Optional[str] = None,
    max_ball: Optional[int] = None,
) -> str:
    """Изменить параметры задания: название, макс. балл, дедлайн, видимость, запрет загрузки (write).

    Изменяет данные на портале (решение владельца от 2026-11-10). Сам
    находит форму редактирования через карточку задания, оверлеит только
    переданные параметры, остальные поля формы отправляет как есть.
    subjects[]/groups[] не трогаются (на портале их селекты пустые, сервер
    сохраняет привязки при их отсутствии в POST). После отправки форма
    перечитывается — в after фактическое состояние. redirect — адрес
    Location ответа на POST (диагностика по редиректу; приходит и при
    успехе).

    Args:
        task_id: id задания (list_tasks / get_task).
        deadline: предельная дата в виде ГГГГ-ММ-ДД или ДД.ММ.ГГГГ;
            пустая строка "" снимает дедлайн; None — не менять.
        visible: True — открыть задание студентам, False — скрыть.
        forbid_late: True — запретить загрузку отчётов после дедлайна.
        name: новое название задания (поле формы name); пустая строка или
            одни пробелы — ошибка; None — не менять.
        max_ball: новый максимальный балл за задание (поле формы
            markpoint), целое число от 1; None — не менять.
    """
    if (
        deadline is None
        and visible is None
        and forbid_late is None
        and name is None
        and max_ball is None
    ):
        return common._dump(
            {"error": "укажите хотя бы один параметр: deadline/visible/forbid_late/name/max_ball"}
        )

    validation_error = pages.validate_task_update(name, max_ball)
    if validation_error:
        return common._dump({"error": validation_error})

    deadline_value: Optional[str] = None
    if deadline is not None:
        deadline_value = common._normalize_deadline(deadline)
        if deadline_value is None:
            return common._dump(
                {"error": "deadline должен быть ГГГГ-ММ-ДД или ДД.ММ.ГГГГ (или '' для снятия)"}
            )

    with common._authed_client() as client:
        show = client.authenticated_get(f"/inside/professor/tasks/{task_id}/show")
        if show.status_code != 200:
            return common._dump({"error": f"HTTP {show.status_code}", "task_id": task_id})
        edit_url = pages.parse_task_card(show.text)["manage"]["edit_url"]
        if not edit_url:
            return common._dump(
                {"error": "ссылка на редактирование не найдена", "task_id": task_id}
            )

        def overlay(form: dict) -> list[tuple[str, str]]:
            checkboxes = dict(form["checkboxes"])
            if deadline_value is not None:
                form["values"]["harddeadline"] = deadline_value
            if name is not None:
                form["values"]["name"] = name
            if max_ball is not None:
                form["values"]["markpoint"] = str(max_ball)
            if visible is not None:
                checkboxes["public"] = visible
            if forbid_late is not None:
                checkboxes["expulsionLine"] = forbid_late
            return common._form_pairs(form["values"]) + common._checkbox_pairs(checkboxes)

        submitted = submit_form(
            client, pages.TASK_UPDATE_ACTION_RE, overlay, None, edit_url
        )
        if not submitted.form:
            return common._dump(
                {
                    "error": f"форма редактирования не найдена (HTTP {submitted.page.status_code})",
                    "task_id": task_id,
                }
            )
        if submitted.after is None:
            return common._dump(
                {
                    "error": f"HTTP {submitted.response.status_code} при отправке формы",
                    "task_id": task_id,
                }
            )

        after_form = submitted.after
        after = {
            "deadline": after_form.get("values", {}).get("harddeadline"),
            "visible": after_form.get("checkboxes", {}).get("public"),
            "forbid_late": after_form.get("checkboxes", {}).get("expulsionLine"),
            "name": after_form.get("values", {}).get("name"),
            "max_ball": after_form.get("values", {}).get("markpoint"),
        }

    return common._dump(
        {
            "task_id": task_id,
            "redirect": submitted.response.headers.get("location"),
            "submitted": {
                "deadline": deadline_value,
                "visible": visible,
                "forbid_late": forbid_late,
                "name": name,
                "max_ball": max_ball,
            },
            "after": after,
        }
    )


@common.tool_errors
def create_material(
    name: str,
    subject: str,
    groups: list[str],
    file_path: Optional[str] = None,
    url: Optional[str] = None,
    visible: bool = False,
    notify: bool = False,
    semester: Optional[str] = None,
) -> str:
    """Загрузить учебный материал — файл или внешнюю ссылку (write).

    Изменяет данные на портале (решение владельца от 2026-11-10). По умолчанию
    материал скрыт от студентов (visible=False) и без почтового уведомления
    (notify=False) — безопасные значения для автоматической загрузки; портал
    в браузере ведёт себя иначе (уведомление включено по умолчанию).

    Создание подтверждается по новому id: перед POST снимается
    отфильтрованный список материалов (те же фильтры, что и при поиске
    после отправки), созданной считается только строка с точным названием,
    которой не было в снимке — поэтому отказ формы (Laravel отвечает тем же
    302, что и успех) честно даёт created=false. Если материал с таким
    названием уже существовал, в ответе same_name_before (сколько таких
    строк было до отправки) и warning: возможный дубликат, проверьте
    список. redirect — адрес Location ответа на POST (диагностика по
    редиректу; приходит и при успехе).

    Args:
        name: название материала.
        subject: id дисциплины (filter_options list_materials/list_reports).
        groups: id групп (filter_options list_materials/list_reports).
        file_path: локальный файл для загрузки (до 8 МБ) — либо он, либо url.
        url: внешняя ссылка на материал — либо она, либо file_path.
        visible: True — сразу открыть студентам.
        notify: True — отправить студентам почтовое уведомление.
        semester: id семестра; по умолчанию — выбранный в форме портала.
    """
    if bool(file_path) == bool(url):
        return common._dump({"error": "укажите ровно один источник: file_path ИЛИ url"})

    filename: Optional[str] = None
    upload: tuple[str, bytes] | None = None
    if file_path:
        error, upload = common._read_upload(file_path)
        if error:
            return common._dump({"error": error})
        filename = upload[0]

    with common._authed_client() as client:
        # The create route is state-changing (/create): fetched explicitly
        # with readonly=False — the only way past the read-only boundary.
        create_page = client.authenticated_get(
            "/inside/professor/materials/create", readonly=False
        )
        form = common._form_from_response(
            create_page, pages.parse_form_fields, pages.MATERIALS_STORE_ACTION_RE
        )
        if not form:
            return common._dump(
                {
                    "error": f"форма создания материала не найдена (HTTP {create_page.status_code})"
                }
            )

        semester_value = semester or form["values"].get("semesters") or ""
        data = {
            "token": form["values"].get("token", ""),
            "name": name,
            "semesters": semester_value,
            "url": url or "",
            "file-deleted": "",
        }
        pairs = common._form_pairs(data)
        pairs.append(("subjects[]", str(subject)))
        for group_id in groups:
            pairs.append(("groups[]", str(group_id)))
        if visible:
            pairs.append(("isPublic", "on"))
        if notify:
            pairs.append(("isNeedNotification", "on"))

        # Snapshot of the filtered list before the POST: a creation counts
        # only when a same-named row carries an id absent from the snapshot.
        # A Laravel validation error answers with the same 302 as success,
        # and a same-named material may already exist (retry after a
        # timeout), so the name alone proves nothing.
        before_rows = _listing_rows(
            client,
            "/inside/professor/materials",
            {"text": name, "perPage": 25, "semester": semester_value},
            pages.parse_materials,
            "materials",
        )
        before_ids = {row["material_id"] for row in before_rows}
        same_name_before = sum(1 for row in before_rows if row["name"] == name)

        files = {"file": upload} if upload is not None else None
        response = client.post_multipart(form["action"], pairs, files)
        if response.status_code not in (200, 302):
            return common._dump(
                {
                    "error": f"HTTP {response.status_code} при отправке формы",
                    "redirect": response.headers.get("location"),
                }
            )

        # Confirm the upload: find the material in the list by exact name.
        # Search in the semester we posted to, not the portal default:
        # they differ when a material is created for a non-current semester.
        listing_rows = _listing_rows(
            client,
            "/inside/professor/materials",
            {"text": name, "perPage": 25, "semester": semester_value},
            pages.parse_materials,
            "materials",
        )
        found = [
            row
            for row in listing_rows
            if row["name"] == name and row["material_id"] not in before_ids
        ]

    result = {
        "created": bool(found),
        "same_name_before": same_name_before,
        "material": found[0] if found else None,
        "redirect": response.headers.get("location"),
        "http_status": response.status_code,
        "submitted": {
            "name": name,
            "subject": subject,
            "groups": groups,
            "semester": semester_value,
            "visible": visible,
            "notify": notify,
            "source": filename or url,
        },
    }
    if same_name_before:
        result["warning"] = (
            "Материал с таким названием уже существовал до отправки — "
            "возможный дубликат; проверьте список материалов."
        )
    return common._dump(result)


@common.tool_errors
def edit_material(
    material_id: int,
    visible: bool,
    semester: Optional[str] = None,
) -> str:
    """Переключить видимость учебного материала (write).

    Изменяет данные на портале (решение владельца от 2026-11-10). Загружает
    форму правки GET /inside/professor/materials/{sem}/{id}/edit, меняет
    только чекбокс isPublic, остальные поля отправляет как есть. Чекбокс
    isNeedNotification не отправляется вовсе: отсутствующий чекбокс Laravel
    считает выключенным, поэтому повторное сохранение не рассылает студентам
    повторных почтовых уведомлений. subjects[]/groups[] не трогаются (селекты
    в форме пустые, сервер сохраняет привязки при их отсутствии в POST).
    После отправки форма перечитывается — в after фактическое состояние.

    Args:
        material_id: id материала (list_materials: поля material_id/edit_url).
        visible: True — открыть материал студентам, False — скрыть.
        semester: id семестра материала; по умолчанию — текущий семестр
            портала. Для материала прошлого семестра передавайте явно
            (семестр виден в edit_url строки list_materials —
            /materials/{sem}/{id}/edit), иначе форма правки может
            не найтись.
    """
    with common._authed_client() as client:
        semester_value = semester
        if semester_value is None:
            # Create route is state-changing: form page fetched past the
            # read-only boundary (write tool, only for the semester lookup).
            create_page = client.authenticated_get(
                "/inside/professor/materials/create", readonly=False
            )
            semester_value = pages.selected_value(create_page.text, "semesters")
        if not semester_value:
            return common._dump(
                {
                    "error": "не удалось определить семестр; передайте semester явно",
                    "material_id": material_id,
                }
            )

        edit_url = f"/inside/professor/materials/{semester_value}/{material_id}/edit"

        def overlay(form: dict) -> list[tuple[str, str]]:
            checkboxes = dict(form["checkboxes"])
            # Omit isNeedNotification entirely: an absent checkbox counts as
            # off in Laravel, so re-saving never re-sends the mail
            # notification.
            checkboxes.pop("isNeedNotification", None)
            checkboxes["isPublic"] = visible
            return common._form_pairs(form["values"]) + common._checkbox_pairs(checkboxes)

        submitted = submit_form(
            client, pages.MATERIAL_UPDATE_ACTION_RE, overlay, None, edit_url
        )
        if not submitted.form:
            return common._dump(
                {
                    "error": f"форма правки материала не найдена (HTTP {submitted.page.status_code})",
                    "material_id": material_id,
                    "edit_url": edit_url,
                }
            )
        if submitted.after is None:
            return common._dump(
                {
                    "error": f"HTTP {submitted.response.status_code} при отправке формы",
                    "material_id": material_id,
                }
            )

        # The re-read inside the pipeline reports the actual state after
        # the submit.
        after = {"visible": submitted.after.get("checkboxes", {}).get("isPublic")}

    return common._dump(
        {
            "material_id": material_id,
            "submitted": {"visible": visible, "semester": semester_value},
            "after": after,
        }
    )


@common.tool_errors
def create_notice(
    title: str,
    descr: str,
    subjects: list[str],
    groups: list[str],
    notice_type: Optional[str] = None,
    start: Optional[str] = None,
    end: Optional[str] = None,
    semester: Optional[str] = None,
    file_path: Optional[str] = None,
) -> str:
    """Создать объявление для студентов (write).

    Изменяет данные на портале (решение владельца от 2026-11-10). Сначала
    GET /inside/professor/notice/create/{sem} — свежий CSRF-токен и значения
    формы по умолчанию, затем POST /inside/professor/notice/ (multipart):
    дисциплины идут как idepc[], группы как grid[], тип — select формы
    (info/danger/warning/succes), окно показа — startDatetime/endDatetime
    (datetime-local). Создание подтверждается по новому id: перед POST
    снимается список (/inside/professor/notice/new, фильтр text — те же
    фильтры, что и при поиске после отправки), созданной считается только
    строка с точным заголовком, которой не было в снимке — поэтому отказ
    формы (Laravel отвечает тем же 302, что и успех) честно даёт
    created=false. Если объявление с таким заголовком уже существовало,
    в ответе same_name_before (сколько таких строк было до отправки) и
    warning: возможный дубликат, проверьте список. redirect — адрес
    Location ответа на POST (диагностика по редиректу; приходит и при
    успехе).

    Args:
        title: заголовок объявления.
        descr: текст объявления (может быть пустым).
        subjects: id дисциплин (idepc[]; значения — в форме создания).
        groups: id групп (grid[]).
        notice_type: тип — value ('info', 'danger', 'warning', 'succes') или
            подпись ('Информация', 'Важное', 'Предупреждение', 'Поздравление');
            по умолчанию первый пункт списка формы ('info'), как в браузере.
        start: дата начала показа 'ГГГГ-ММ-ДДTЧЧ:ММ' или 'ДД.ММ.ГГГГ ЧЧ:ММ';
            None — оставить значение формы (портал подставляет текущий момент);
            '' — очистить поле.
        end: дата окончания показа, те же форматы; None — оставить значение
            формы; '' — очистить поле.
        semester: id семестра; по умолчанию — выбранный в форме портала ('28').
        file_path: необязательный вложенный файл (до 8 МБ).
    """
    start_value: Optional[str] = None
    if start is not None:
        start_value = common._normalize_notice_datetime(start)
        if start_value is None:
            return common._dump(
                {"error": "start должен быть ГГГГ-ММ-ДДTЧЧ:ММ или ДД.ММ.ГГГГ ЧЧ:ММ (или '')"}
            )
    end_value: Optional[str] = None
    if end is not None:
        end_value = common._normalize_notice_datetime(end)
        if end_value is None:
            return common._dump(
                {"error": "end должен быть ГГГГ-ММ-ДДTЧЧ:ММ или ДД.ММ.ГГГГ ЧЧ:ММ (или '')"}
            )

    filename: Optional[str] = None
    upload: tuple[str, bytes] | None = None
    if file_path:
        error, upload = common._read_upload(file_path)
        if error:
            return common._dump({"error": error})
        filename = upload[0]

    with common._authed_client() as client:
        # The create route is state-changing (/create): fetched explicitly
        # with readonly=False — the only way past the read-only boundary.
        create_page = client.authenticated_get(
            f"/inside/professor/notice/create/{semester}"
            if semester
            else "/inside/professor/notice/create",
            readonly=False,
        )
        form = common._form_from_response(
            create_page, pages.parse_form_fields, pages.NOTICE_STORE_ACTION_RE
        )
        if not form and not semester:
            # The create route may require the semester segment (sidebar
            # links always carry it); take the portal default from the
            # notice list and retry.
            listing = client.authenticated_get("/inside/professor/notice/new")
            default_semester = pages.parse_notices(listing.text).get(
                "default_semester"
            )
            if default_semester:
                create_page = client.authenticated_get(
                    f"/inside/professor/notice/create/{default_semester}",
                    readonly=False,
                )
                form = common._form_from_response(
                    create_page, pages.parse_form_fields, pages.NOTICE_STORE_ACTION_RE
                )
        if not form:
            return common._dump(
                {
                    "error": (
                        "форма создания объявления не найдена "
                        f"(HTTP {create_page.status_code}); передайте semester явно"
                    )
                }
            )

        type_options = form["selects"].get("type", {}).get("options") or None
        if notice_type is None:
            # The parser already mirrors the browser: a select with no
            # marked option carries its first option in form["values"].
            # A form without the select at all falls back to the first
            # known option — never post an empty type.
            options = type_options or pages.KNOWN_NOTICE_TYPES
            type_value = form["values"].get("type") or options[0]["value"]
            type_reported = next(
                (o for o in options if o["value"] == type_value),
                {"value": type_value, "label": type_value},
            )
        else:
            resolved_type = pages.resolve_notice_type(notice_type, type_options)
            if resolved_type is None:
                return common._dump(
                    {
                        "error": f"тип '{notice_type}' не найден",
                        "type_options": type_options or pages.KNOWN_NOTICE_TYPES,
                    }
                )
            type_value = resolved_type["value"]
            type_reported = resolved_type

        semester_value = semester or form["values"].get("semester") or ""
        data = {
            "token": form["values"].get("token", ""),
            "semester": semester_value,
            "title": title,
            "descr": descr,
            "type": type_value,
            "upload-deleted": form["values"].get("upload-deleted", ""),
        }
        if start_value is not None:
            data["startDatetime"] = start_value
        if end_value is not None:
            data["endDatetime"] = end_value
        pairs = common._form_pairs(data)
        for subject_id in subjects:
            pairs.append(("idepc[]", str(subject_id)))
        for group_id in groups:
            pairs.append(("grid[]", str(group_id)))

        # Snapshot of the filtered list before the POST: a creation counts
        # only when a same-titled row carries an id absent from the
        # snapshot. A Laravel validation error answers with the same 302 as
        # success, and a same-titled notice may already exist (retry after
        # a timeout), so the title alone proves nothing.
        before_rows = _listing_rows(
            client,
            "/inside/professor/notice/new",
            {"text": title, "semester": semester_value},
            pages.parse_notices,
            "notices",
        )
        before_ids = {row["notice_id"] for row in before_rows}
        same_name_before = sum(1 for row in before_rows if row["title"] == title)

        files = {"upload": upload} if upload is not None else None
        response = client.post_multipart(form["action"], pairs, files)
        if response.status_code not in (200, 302):
            return common._dump(
                {
                    "error": f"HTTP {response.status_code} при отправке формы",
                    "redirect": response.headers.get("location"),
                }
            )

        # Confirm the creation: find the notice in the list by exact title.
        # Search in the semester we posted to, not the portal default:
        # they differ when a notice is created for a non-current semester.
        listing_rows = _listing_rows(
            client,
            "/inside/professor/notice/new",
            {"text": title, "semester": semester_value},
            pages.parse_notices,
            "notices",
        )
        found = [
            row
            for row in listing_rows
            if row["title"] == title and row["notice_id"] not in before_ids
        ]

    result = {
        "created": bool(found),
        "same_name_before": same_name_before,
        "notice": found[0] if found else None,
        "redirect": response.headers.get("location"),
        "http_status": response.status_code,
        "submitted": {
            "title": title,
            "descr": descr,
            "subjects": subjects,
            "groups": groups,
            "type": type_reported,
            "start": start_value,
            "end": end_value,
            "semester": semester_value,
            "file": filename,
        },
    }
    if same_name_before:
        result["warning"] = (
            "Объявление с таким заголовком уже существовало до отправки — "
            "возможный дубликат; проверьте список объявлений."
        )
    return common._dump(result)


TOOLS = [
    (grade_report, common.WRITE),
    (edit_task, common.WRITE),
    (create_material, common.WRITE),
    (edit_material, common.WRITE),
    (create_notice, common.WRITE),
]
