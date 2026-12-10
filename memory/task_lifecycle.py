"""
Автоматический жизненный цикл задач и автосохранение результатов (I3, I4).
Регистрация задачи системой (а не промптом) и запись промежуточных результатов
инструментов через TaskResultsManager — enforcement over instruction.
"""

from typing import Any

from memory.task_results import TaskResultsManager
from memory.task_tracker import TaskTracker

DEFAULT_DB_PATH = "memory/agent_memory.db"
MAX_DESCRIPTION_LENGTH = 200
MAX_ATTEMPT_RESULT_LENGTH = 500

# Инструменты, результат которых сохраняется автоматически (T003, п.2).
AUTOSAVE_ACTIONS = frozenset(
    {
        ("browser", "search_google"),
        ("browser", "extract_content"),
        ("browser", "navigate"),
        ("browser", "get_text"),
    }
)


def _truncate(text: str, limit: int) -> str:
    text = text.strip()
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _is_success(result: Any) -> bool:
    return isinstance(result, dict) and result.get("success") is True


def _make_title(category: str, action: str, params: dict[str, Any]) -> str:
    if action == "search_google":
        query = params.get("query") or params.get("search_query") or params.get("text", "")
        return f"Поиск Google: {query}"
    if action in ("extract_content", "navigate"):
        url = params.get("url") or params.get("link") or params.get("page_url", "")
        label = "Извлечение контента" if action == "extract_content" else "Навигация"
        return f"{label}: {url}"
    if action == "get_text":
        selector = params.get("selector") or params.get("element", "body")
        return f"Текст страницы: {selector}"
    return f"{category}/{action}"


class TaskLifecycle:
    """Связывает задачи, попытки и результаты в единый автоматический поток (I3, I4)."""

    def __init__(self, db_path: str = DEFAULT_DB_PATH):
        self.db_path = db_path
        self.tracker = TaskTracker(db_path)
        self.results = TaskResultsManager(db_path)

    def ensure_task(
        self, session_id: str, description: str, parent_task_id: int | None = None
    ) -> int:
        """Возвращает открытую задачу сессии или создаёт новую (идемпотентно).

        Одно «направление работы» — один открытый (in_progress) task_id на сессию;
        явный parent_task_id фиксирует иное направление и всегда создаёт новую задачу.
        """
        if parent_task_id is None:
            open_task_id = self.get_open_task_id(session_id)
            if open_task_id is not None:
                return open_task_id
        metadata = {"parent_task_id": parent_task_id} if parent_task_id is not None else None
        return self.tracker.create_task(
            session_id, _truncate(description, MAX_DESCRIPTION_LENGTH), metadata
        )

    def get_open_task_id(self, session_id: str) -> int | None:
        """ID открытой (in_progress) задачи сессии, если такая есть."""
        for task in self.tracker.get_incomplete_tasks(session_id):
            if task["status"] == "in_progress":
                return task["id"]
        return None

    def finalize_attempt(
        self,
        task_id: int,
        actions_taken: list[str],
        result: str,
        *,
        success: bool,
        error_message: str | None = None,
        final_status: str,
    ) -> int:
        """Фиксирует попытку выполнения и переводит задачу в итоговый статус."""
        attempt_id = self.tracker.add_attempt(
            task_id=task_id,
            actions_taken=actions_taken,
            result=_truncate(result, MAX_ATTEMPT_RESULT_LENGTH),
            success=success,
            error_message=error_message,
        )
        self.tracker.update_task_status(
            task_id, final_status, completed=final_status == "completed"
        )
        return attempt_id

    def autosave_tool_result(
        self,
        session_id: str,
        category: str,
        action: str,
        params: dict[str, Any],
        result: Any,
        *,
        task_id: int | None = None,
    ) -> int | None:
        """Записывает результат инструмента в task_results с привязкой к задаче (I4).

        Сохраняются только успешные результаты инструментов из AUTOSAVE_ACTIONS;
        для остальных вызовов возвращает None. Явный task_id важен при resume в
        новой сессии: открытой задачи у этой сессии ещё нет.
        """
        if (category, action) not in AUTOSAVE_ACTIONS or not _is_success(result):
            return None
        return self.results.save_result(
            session_id=session_id,
            result_type=f"{category}_{action}",
            content=result,
            title=_make_title(category, action, params),
            task_id=task_id if task_id is not None else self.get_open_task_id(session_id),
        )


_lifecycle: TaskLifecycle | None = None


def get_task_lifecycle(db_path: str = DEFAULT_DB_PATH) -> TaskLifecycle:
    """Возвращает глобальный экземпляр жизненного цикла задач."""
    global _lifecycle
    if _lifecycle is None:
        _lifecycle = TaskLifecycle(db_path)
    return _lifecycle


def ensure_task(session_id: str, description: str, parent_task_id: int | None = None) -> int:
    """Создаёт задачу пользовательского запроса идемпотентно (контракт T003)."""
    return get_task_lifecycle().ensure_task(session_id, description, parent_task_id)
