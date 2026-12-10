"""T003: автоматический жизненный цикл задач и автосохранение результатов (I3–I4)."""

import json
import sqlite3
from types import SimpleNamespace

import pytest


def _query(db_path: str, sql: str, params: tuple = ()) -> list[tuple]:
    conn = sqlite3.connect(db_path)
    try:
        return conn.execute(sql, params).fetchall()
    finally:
        conn.close()


@pytest.fixture()
def lifecycle(db_path, monkeypatch):
    """TaskLifecycle на временной БД; модульный синглтон перенаправлен сюда же."""
    import memory.task_lifecycle as task_lifecycle

    instance = task_lifecycle.TaskLifecycle(db_path=db_path)
    monkeypatch.setattr(task_lifecycle, "_lifecycle", instance)
    return instance


# --- Юнит: ensure_task (I3) ---


def test_ensure_task_creates_once_per_session(lifecycle, db_path):
    from memory.task_lifecycle import ensure_task

    first = ensure_task("sess-1", "Проанализировать выдачу Google")
    second = ensure_task("sess-1", "Проанализировать выдачу Google")

    assert first == second
    assert len(_query(db_path, "SELECT id FROM tasks")) == 1


def test_ensure_task_new_session_new_task(lifecycle):
    from memory.task_lifecycle import ensure_task

    assert ensure_task("sess-1", "Задача") != ensure_task("sess-2", "Задача")


def test_ensure_task_explicit_parent_starts_new_task(lifecycle):
    """Явный parent_task_id — иное направление работы, открытая задача не переиспользуется."""
    from memory.task_lifecycle import ensure_task

    first = ensure_task("sess-1", "Родительская задача")
    second = ensure_task("sess-1", "Подзадача", parent_task_id=first)

    assert second != first


# --- Интеграция с agent_loop: LLM и инструменты мокаются, сеть не используется ---


def _completion_final(text: str = "Готово."):
    message = SimpleNamespace(content=text, tool_calls=None)
    return SimpleNamespace(choices=[SimpleNamespace(message=message)], usage=None)


def _completion_tool_call(name: str, arguments: dict):
    tool_call = SimpleNamespace(
        id="call-1",
        function=SimpleNamespace(name=name, arguments=json.dumps(arguments)),
    )
    message = SimpleNamespace(content="", tool_calls=[tool_call])
    return SimpleNamespace(choices=[SimpleNamespace(message=message)], usage=None)


class _FakeMemory:
    async def add_conversation(self, session_id, role, content, metadata=None):
        return None

    async def build_context_prompt(self, query, session_id, **kwargs):
        return ""


class _FakeResults:
    def build_results_context(self, session_id, limit=5):
        return ""


async def _fake_execute_tool(name, arguments, session_id="", task_id=None):
    return {"success": True, "tool": name}


def _patch_agent_env(monkeypatch, tmp_path, completions, *, patch_execute_tool=True):
    """Моки LLM/памяти; задачи, попытки, результаты и чекпоинты пишутся во временную БД."""
    import main
    from memory.checkpoints import CheckpointManager
    from memory.task_lifecycle import TaskLifecycle

    remaining = list(completions)

    async def fake_create_completion(messages, tools=None, tool_choice="auto", **kwargs):
        return remaining.pop(0)

    monkeypatch.setattr(main.llm_provider, "create_completion", fake_create_completion)
    if patch_execute_tool:
        monkeypatch.setattr(main, "execute_tool", _fake_execute_tool)
    monkeypatch.setattr(main, "get_memory_manager", lambda: _FakeMemory())
    monkeypatch.setattr(main, "get_results_manager", lambda: _FakeResults())
    db_file = tmp_path / "task_lifecycle.db"
    monkeypatch.setattr(
        main, "get_checkpoint_manager", lambda: CheckpointManager(db_path=str(db_file))
    )
    monkeypatch.setattr(main, "get_task_lifecycle", lambda: TaskLifecycle(db_path=str(db_file)))
    return main, str(db_file)


async def test_agent_loop_registers_task_automatically(monkeypatch, tmp_path):
    """Регистрация задачи — ответственность системы: после успешного agent_loop
    в tasks есть запись с описанием из запроса и статусом completed (I3)."""
    main, db_file = _patch_agent_env(monkeypatch, tmp_path, [_completion_final("Готово.")])

    result = await main.agent_loop("Проанализировать выдачу Google", "sess-task")

    assert result == "Готово."
    rows = _query(
        db_file, "SELECT description, status FROM tasks WHERE session_id = ?", ("sess-task",)
    )
    assert rows == [("Проанализировать выдачу Google", "completed")]


async def test_tool_results_autosaved(monkeypatch, tmp_path):
    """Выдача поисковика после tool_use(category='browser', action='search_google')
    попадает в task_results с привязкой к task_id, а не только в RAM (I4)."""
    main, db_file = _patch_agent_env(
        monkeypatch,
        tmp_path,
        [
            _completion_tool_call(
                "tool_use",
                {
                    "category": "browser",
                    "action": "search_google",
                    "params": {"query": "ubsoft.ru"},
                },
            ),
            _completion_final("Готово."),
        ],
        patch_execute_tool=False,
    )

    async def fake_search_google(query):
        return {
            "success": True,
            "query": query,
            "results": [{"title": "Ubisoft", "url": "https://ubisoft.com"}],
            "count": 1,
        }

    monkeypatch.setattr(main, "browser_search_google", fake_search_google)

    await main.agent_loop("Проверь ubsoft.ru в выдаче Google", "sess-save")

    tasks = _query(db_file, "SELECT id FROM tasks WHERE session_id = ?", ("sess-save",))
    assert len(tasks) == 1
    task_id = tasks[0][0]

    rows = _query(db_file, "SELECT task_id, result_type, title, content FROM task_results")
    assert len(rows) == 1
    saved_task_id, result_type, title, content_json = rows[0]
    assert saved_task_id == task_id
    assert result_type == "browser_search_google"
    assert "ubsoft.ru" in title
    content = json.loads(content_json)
    assert content["query"] == "ubsoft.ru"
    assert content["results"][0]["url"] == "https://ubisoft.com"


async def test_attempt_recorded_on_limit(monkeypatch, tmp_path):
    """При исчерпании итераций: попытка с success=0, статус задачи не completed (I3)."""
    main, db_file = _patch_agent_env(
        monkeypatch,
        tmp_path,
        [
            _completion_tool_call("run_shell", {"command": "ls"}),
            _completion_tool_call("run_shell", {"command": "ls"}),
        ],
    )
    monkeypatch.setattr(main, "MAX_ITERATIONS", 2)

    result = await main.agent_loop("Долгая задача", "sess-limit")

    # Структурированный статус (T007, п.5)
    assert result["status"] == "limit_hit"
    assert result["message"] == "Достигнут лимит итераций. Задача не завершена."
    assert result["checkpoint_id"] is not None
    attempts = _query(db_file, "SELECT success, error_message FROM task_attempts")
    assert len(attempts) == 1
    assert attempts[0][0] == 0
    statuses = _query(db_file, "SELECT status FROM tasks WHERE session_id = ?", ("sess-limit",))
    assert statuses == [("in_progress",)]


async def test_attempt_recorded_on_error(monkeypatch, tmp_path):
    """При ошибке: попытка с success=0 и error_message, статус задачи failed (I3)."""
    main, db_file = _patch_agent_env(monkeypatch, tmp_path, [])

    async def boom(messages, tools=None, tool_choice="auto", **kwargs):
        raise RuntimeError("LLM упал")

    monkeypatch.setattr(main.llm_provider, "create_completion", boom)

    with pytest.raises(RuntimeError, match="LLM упал"):
        await main.agent_loop("Задача с ошибкой", "sess-err")

    attempts = _query(db_file, "SELECT success, error_message FROM task_attempts")
    assert len(attempts) == 1
    assert attempts[0][0] == 0
    assert attempts[0][1] == "LLM упал"
    statuses = _query(db_file, "SELECT status FROM tasks WHERE session_id = ?", ("sess-err",))
    assert statuses == [("failed",)]


async def test_explicit_result_save_still_works(monkeypatch, tmp_path):
    """Явный result/save продолжает работать и привязывается к текущей задаче (I4)."""
    import main
    import tools.result_tools as result_tools
    from memory.task_lifecycle import TaskLifecycle
    from memory.task_results import TaskResultsManager

    db_file = tmp_path / "task_lifecycle.db"
    lifecycle = TaskLifecycle(db_path=str(db_file))
    monkeypatch.setattr(main, "get_task_lifecycle", lambda: lifecycle)
    monkeypatch.setattr(result_tools, "_results_manager", TaskResultsManager(db_path=str(db_file)))

    task_id = lifecycle.ensure_task("sess-manual", "Ручное сохранение")

    response = await main.execute_tool(
        "tool_use",
        {
            "category": "result",
            "action": "save",
            "params": {
                "content": {"urls": ["https://example.com"]},
                "result_type": "manual",
                "title": "Явный результат",
            },
        },
        "sess-manual",
    )

    assert response["success"] is True
    rows = _query(db_file, "SELECT task_id, result_type, title FROM task_results")
    assert rows == [(task_id, "manual", "Явный результат")]
