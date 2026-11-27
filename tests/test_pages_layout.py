"""Offline tests for the header-based reading of portal list tables.

The five list parsers must read cells by column header: an inserted
portal column must not shift any field, and a drifted layout (missing
header, missing table) must return `parse_warning` instead of silently
empty or shifted data.
"""

from guap_teacher_mcp.pages import (
    NOTICE_STORE_ACTION_RE,
    parse_form_fields,
    parse_group_grades,
    parse_materials,
    parse_notices,
    parse_reports,
    parse_tasks,
)

# The reports table of /inside/professor/reports with a portal column
# «НОВЫЙ СТОЛБЕЦ» inserted before «Статус»: with header-based reading the
# fields keep their meaning, so the comment lands in student_comment.
REPORTS_SHIFTED_HTML = """
<html><body><table>
  <tr><th></th><th>Студент</th><th>Группа</th><th>Задание</th><th>НОВЫЙ СТОЛБЕЦ</th>
      <th>Статус</th><th>Комментарий студента</th><th>Комментарий преподавателя</th>
      <th>Предельная дата загрузки</th><th>Дата загрузки</th><th>Время проверки</th></tr>
  <tr>
    <td><a href="/inside/professor/reports/300001/edit">Смотреть</a>
        <a href="/inside/professor/reports/300001/download">Скачать</a></td>
    <td><a href="/inside/profile/900001">Иванов И. И.</a></td>
    <td>0000</td>
    <td><a href="/inside/professor/tasks/900001/show">ЛР 1</a></td>
    <td>—</td>
    <td>ожидает проверки</td><td>поставь максимальный балл</td><td></td>
    <td>не задана</td><td>01.11.2026 10:00:00</td><td></td>
  </tr>
</table></body></html>
"""


def test_parse_reports_warns_on_header_mismatch() -> None:
    # (a) inserted column: fields stay in place, no warning
    data = parse_reports(REPORTS_SHIFTED_HTML)
    assert "parse_warning" not in data
    assert data["count"] == 1
    row = data["reports"][0]
    assert row["report_id"] == 300001
    assert row["download_url"] == "/inside/professor/reports/300001/download"
    assert row["student"] == "Иванов И. И."
    assert row["student_id"] == 900001
    assert row["group"] == "0000"
    assert row["task"] == "ЛР 1"
    assert row["status"] == "ожидает проверки"
    assert row["student_comment"] == "поставь максимальный балл"
    assert row["teacher_comment"] == ""
    assert row["deadline"] == "не задана"
    assert row["uploaded_at"] == "01.11.2026 10:00:00"
    assert row["checked_at"] == ""

    # (b) renamed header: empty result + a warning naming the header
    drifted = REPORTS_SHIFTED_HTML.replace("<th>Статус</th>", "<th>Новый статус</th>")
    data = parse_reports(drifted)
    assert data["count"] == 0
    assert data["reports"] == []
    assert "Статус" in data["parse_warning"]

    # (c) no table at all
    data = parse_reports("<html><body>нет таблицы</body></html>")
    assert data["count"] == 0
    assert data["reports"] == []
    assert data["parse_warning"] == "таблица не найдена"


TASKS_SHIFTED_HTML = """
<html><body><table>
  <tr><th>Действия</th><th>№ в сем</th><th>Дисциплина</th><th>Название</th>
      <th>НОВЫЙ СТОЛБЕЦ</th><th>Тип</th><th>Предельная дата выполнения</th>
      <th>Видимость студенту</th><th>Дата изменения</th></tr>
  <tr>
    <td><a href="/inside/professor/tasks/900001/show"></a>
        <a href="/inside/professor/tasks/28/900001/edit"></a></td>
    <td>1</td>
    <td><a href="/inside/subjects/300001">Тестовая дисциплина</a></td>
    <td><a href="/inside/professor/tasks/900001/show">ЛР</a></td>
    <td>—</td>
    <td>Лабораторная работа</td><td>Не указана</td><td></td>
    <td>5-го ноября 2026 в 23:00</td>
  </tr>
</table></body></html>
"""


def test_parse_tasks_inserted_column_keeps_fields() -> None:
    data = parse_tasks(TASKS_SHIFTED_HTML)
    assert "parse_warning" not in data
    assert data["count"] == 1
    row = data["tasks"][0]
    assert row["task_id"] == 900001
    assert row["order"] == "1"
    assert row["subject"] == "Тестовая дисциплина"
    assert row["subject_id"] == 300001
    assert row["name"] == "ЛР"
    assert row["task_url"] == "/inside/professor/tasks/900001/show"
    assert row["type"] == "Лабораторная работа"
    assert row["deadline"] == "Не указана"
    assert row["visible_to_students"] is False
    assert row["updated_at"] == "5-го ноября 2026 в 23:00"


def test_parse_tasks_warns_on_missing_header() -> None:
    drifted = TASKS_SHIFTED_HTML.replace("<th>Тип</th>", "<th>Вид работ</th>")
    data = parse_tasks(drifted)
    assert data["count"] == 0
    assert data["tasks"] == []
    assert "Тип" in data["parse_warning"]


MATERIALS_SHIFTED_HTML = """
<html><body><table>
  <tr><th>Действия</th><th>Файл/Ссылка</th><th>Дисциплина</th><th>Название</th>
      <th>НОВЫЙ СТОЛБЕЦ</th><th>Группа</th><th>Видимость</th><th>Дата добавления</th></tr>
  <tr>
    <td><a href="/inside/professor/materials/28/300001/edit"></a>
        <a href="/inside/professor/materials/300001/remove"></a></td>
    <td><a href="/storage/materials/9/material.pdf">material.pdf</a></td>
    <td><a href="/inside/subjects/300002">Тестовая дисциплина</a></td>
    <td>Учебные материалы</td><td>—</td><td>0000 0001</td><td>видим</td>
    <td>01.11.2026 12:00:00</td>
  </tr>
</table></body></html>
"""


def test_parse_materials_inserted_column_keeps_fields() -> None:
    data = parse_materials(MATERIALS_SHIFTED_HTML)
    assert "parse_warning" not in data
    assert data["count"] == 1
    row = data["materials"][0]
    assert row["material_id"] == 300001
    assert row["edit_url"] == "/inside/professor/materials/28/300001/edit"
    assert row["name"] == "Учебные материалы"
    assert row["file_text"] == "material.pdf"
    assert row["file_url"] == "/storage/materials/9/material.pdf"
    assert row["subject"] == "Тестовая дисциплина"
    assert row["subject_id"] == 300002
    assert row["groups"] == "0000 0001"
    assert row["visible"] is True
    assert row["added_at"] == "01.11.2026 12:00:00"


def test_parse_materials_warns_on_missing_header() -> None:
    drifted = MATERIALS_SHIFTED_HTML.replace(
        "<th>Видимость</th>", "<th>Доступность</th>"
    )
    data = parse_materials(drifted)
    assert data["count"] == 0
    assert data["materials"] == []
    assert "Видимость" in data["parse_warning"]


NOTICES_SHIFTED_HTML = """
<html><body><table>
  <tr><th>№</th><th>Заголовок</th><th>Название дисциплины</th><th>Группа</th>
      <th>Активность</th><th>НОВЫЙ СТОЛБЕЦ</th><th>Описание</th><th>Дата создания</th>
      <th>Время показа c</th><th>Время показа по</th><th>Действия</th></tr>
  <tr>
    <td>1</td>
    <td>Тестовое объявление</td>
    <td><a href="/inside/subjects/300002">Тестовая дисциплина</a></td>
    <td><a href="/inside/groups/7001/info">0000</a></td>
    <td><i title="Активно"></i></td>
    <td>—</td>
    <td><span title="Полный текст объявления">Полный тек...</span></td>
    <td>01.11.2026 09:00:00</td>
    <td>01.11.2026 09:00:00</td><td>30.11.2026 09:00:00</td>
    <td><a title="Показать" href="/inside/professor/notice/600001/28"></a>
        <a title="Копировать" href="/inside/professor/notice/600001/28/copy"></a>
        <a title="Удалить" href="/inside/professor/notice/600001/28/remove"></a>
        <a title="Редактировать" href="/inside/professor/notice/600001/28/edit"></a></td>
  </tr>
</table></body></html>
"""


def test_parse_notices_inserted_column_keeps_fields() -> None:
    data = parse_notices(NOTICES_SHIFTED_HTML)
    assert "parse_warning" not in data
    assert data["count"] == 1
    row = data["notices"][0]
    assert row["notice_id"] == 600001
    assert row["title"] == "Тестовое объявление"
    assert row["subject"] == "Тестовая дисциплина"
    assert row["subject_id"] == 300002
    assert row["groups"] == [{"group_id": 7001, "name": "0000"}]
    assert row["active"] == "Активно"
    assert row["description"] == "Полный текст объявления"
    assert row["created_at"] == "01.11.2026 09:00:00"
    assert row["show_from"] == "01.11.2026 09:00:00"
    assert row["show_until"] == "30.11.2026 09:00:00"
    assert row["actions"] == {
        "view": "/inside/professor/notice/600001/28",
        "edit": "/inside/professor/notice/600001/28/edit",
        "copy": "/inside/professor/notice/600001/28/copy",
        "remove": "/inside/professor/notice/600001/28/remove",
    }


def test_parse_notices_warns_on_missing_header() -> None:
    drifted = NOTICES_SHIFTED_HTML.replace("<th>Заголовок</th>", "<th>Тема</th>")
    data = parse_notices(drifted)
    assert data["count"] == 0
    assert data["notices"] == []
    assert "Заголовок" in data["parse_warning"]


# The grade sheet with a portal column appended after «Итого»: the
# ФИО/Итого anchors must pin name and total, the extra column is ignored.
GRADES_SHIFTED_HTML = """
<html><body>
<h1>Список группы</h1>
<p>Группа 0000</p>
<table>
  <tr><th>ФИО</th><th>ЛР №1 ТЗ</th><th>ЛР №2</th><th>Итого</th><th>НОВЫЙ СТОЛБЕЦ</th></tr>
  <tr><td>Иванов И. И.</td><td>принят  (5)</td><td>принят  (4)</td><td>9 из 20</td>
      <td>—</td></tr>
  <tr><td>Петров П. П.</td><td></td><td></td><td>0 из 20</td><td></td></tr>
</table>
</body></html>
"""


def test_parse_group_grades_inserted_column_keeps_fields() -> None:
    data = parse_group_grades(GRADES_SHIFTED_HTML)
    assert "parse_warning" not in data
    assert data["group"] == "0000"
    assert data["task_columns"] == ["ЛР №1 ТЗ", "ЛР №2"]
    first, second = data["rows"]
    assert first["name"] == "Иванов И. И."
    assert first["marks"] == [
        {"task": "ЛР №1 ТЗ", "status": "принят", "mark": 5},
        {"task": "ЛР №2", "status": "принят", "mark": 4},
    ]
    assert first["total_mark"] == 9 and first["total_max"] == 20
    assert second["name"] == "Петров П. П."
    assert second["marks"][0] == {"task": "ЛР №1 ТЗ", "status": None, "mark": None}
    assert second["total_mark"] == 0 and second["total_max"] == 20


def test_parse_group_grades_warns_on_missing_header() -> None:
    drifted = GRADES_SHIFTED_HTML.replace("<th>Итого</th>", "<th>Всего</th>")
    data = parse_group_grades(drifted)
    assert data["rows"] == []
    assert data["task_columns"] == []
    assert "Итого" in data["parse_warning"]


def test_empty_table_is_not_a_warning() -> None:
    # A correct-but-empty table is a normal empty result: no parse_warning.
    reports = parse_reports(
        "<html><body><table>"
        "<tr><th></th><th>Студент</th><th>Группа</th><th>Задание</th><th>Статус</th>"
        "<th>Комментарий студента</th><th>Комментарий преподавателя</th>"
        "<th>Предельная дата загрузки</th><th>Дата загрузки</th><th>Время проверки</th>"
        "</tr></table></body></html>"
    )
    assert reports["count"] == 0
    assert reports["reports"] == []
    assert "parse_warning" not in reports
    grades = parse_group_grades(
        "<html><body><table>"
        "<tr><th>ФИО</th><th>ЛР №1</th><th>Итого</th></tr>"
        "</table></body></html>"
    )
    assert grades["rows"] == []
    assert grades["task_columns"] == ["ЛР №1"]
    assert "parse_warning" not in grades


# F17: a single <select> without a marked option submits its first option
# (browser behaviour, same as selected_value) instead of dropping out of
# the POST as None.
SELECT_WITHOUT_SELECTED_HTML = """
<html><body>
<form action="/inside/professor/notice/" method="post" enctype="multipart/form-data">
  <input type="hidden" name="token" value="csrf-x"/>
  <select name="types">
    <option value="2">Лабораторная работа</option>
    <option value="3">Курсовая работа</option>
  </select>
  <select name="subjects[]" multiple="multiple"></select>
  <select name="empty"></select>
</form>
</body></html>
"""


def test_parse_form_fields_select_without_selected_uses_first_option() -> None:
    data = parse_form_fields(SELECT_WITHOUT_SELECTED_HTML, NOTICE_STORE_ACTION_RE)
    values = data["values"]
    # single select without `selected`: the first option is what a browser
    # would submit
    assert values["types"] == "2"
    assert data["selects"]["types"]["selected"] == "2"
    # multi-selects and selects without options keep their behaviour
    assert values["subjects[]"] == []
    assert values["empty"] is None
