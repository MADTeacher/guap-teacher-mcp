"""Session tools of the MCP server: browser login and the session check.

Plain functions registered by server.create_server() through the module's
TOOLS list; shared plumbing is reached as ``common.<name>``.
"""

from __future__ import annotations

from . import common


@common.tool_errors
async def authenticate(timeout_s: int = 180, headless: bool = False) -> str:
    """Войти в Личный кабинет ГУАП (pro.guap.ru) через браузер.

    Открывается Chromium на странице входа; введите логин и пароль вручную —
    код их не видит. После возврата в кабинет сессионные cookie сохраняются
    в файл (см. GUAP_SESSION_PATH, по умолчанию ~/.guap-teacher-mcp/session.json)
    и используются остальными инструментами. Сессия живёт несколько часов.

    Args:
        timeout_s: сколько секунд ждать завершения входа (по умолчанию 180).
        headless: запуск браузера без окна (не рекомендуется при первом входе).
    """
    result = await common.authenticate_with_browser(timeout_s=timeout_s, headless=headless)
    if result.get("success"):
        result["note"] = "Сессия сохранена. Теперь вызовите check_auth_status."
    return common._dump(result)


@common.tool_errors
def check_auth_status() -> str:
    """Проверить, жива ли сохранённая сессия pro.guap.ru.

    Возвращает статус и расположение файла сессии.
    """
    path = common.session_path()
    cookie = common.load_cookie_string()
    if not cookie:
        return common._dump(
            {
                "authenticated": False,
                "reason": f"файл сессии не найден или пуст: {path}",
            }
        )
    with common._portal_lock, common.GuapClient(cookie) as client:
        valid, status = client.check_session()
    return common._dump(
        {
            "authenticated": valid,
            "status": status,
            "session_file": str(path),
        }
    )


TOOLS = [(authenticate, common.AUTH), (check_auth_status, common.READ)]
