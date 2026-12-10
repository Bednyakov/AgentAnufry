"""Тесты resume задачи с места остановки (memory/resume.py, инварианты I5–I6)."""

import json

MESSAGES = [
    {"role": "system", "content": "ты агент"},
    {"role": "user", "content": "проанализируй выдачу по ubsoft.ru"},
    {
        "role": "assistant",
        "content": "",
        "tool_calls": [
            {
                "id": "call-1",
                "type": "function",
                "function": {
                    "name": "tool_use",
                    "arguments": json.dumps(
                        {
                            "category": "browser",
                            "action": "search_google",
                            "params": {"query": "ubsoft.ru"},
                        }
                    ),
                },
            }
        ],
    },
    {
        "role": "tool",
        "tool_call_id": "call-1",
        "content": json.dumps(
            {"success": True, "data": "выдача по ubsoft.ru и ubisoft.com"}, ensure_ascii=False
        ),
    },
]


def _prepare_task_state(db_path: str) -> int:
    """Задача + попытка + результат + чекпоинт limit_hit в tmp-БД (по мотивам инцидента)."""
    from memory.checkpoints import CheckpointManager
    from memory.task_results import TaskResultsManager
    from memory.task_tracker import TaskTracker

    tracker = TaskTracker(db_path=db_path)
    task_id = tracker.create_task("old-session", "Анализ выдачи по ubsoft.ru")
    tracker.add_attempt(
        task_id,
        ["tool_use(browser/search_google)"],
        "Достигнут лимит итераций",
        success=False,
        error_message="лимит итераций",
    )
    tracker.add_insight(task_id, "ubsoft.ru присутствует в выдаче рядом с ubisoft.com")
    TaskResultsManager(db_path=db_path).save_result(
        session_id="old-session",
        result_type="browser_search_google",
        content={"urls": ["https://ubsoft.ru", "https://ubisoft.com"]},
        title="Поиск Google: ubsoft.ru",
        task_id=task_id,
    )
    CheckpointManager(db_path=db_path).save_checkpoint(
        "old-session", MESSAGES, task_id=task_id, iteration=2, status="limit_hit"
    )
    return task_id


def test_build_resume_context_aggregates_state(db_path):
    """build_resume_context собирает задачу, попытки, чекпоинт limit_hit и результаты."""
    from memory.resume import build_resume_context

    task_id = _prepare_task_state(db_path)

    context = build_resume_context(task_id, db_path=db_path)

    assert context["task"]["id"] == task_id
    assert context["task"]["description"] == "Анализ выдачи по ubsoft.ru"
    assert context["task"]["status"] == "in_progress"
    assert len(context["attempts"]) == 1
    assert context["attempts"][0]["success"] is False
    assert context["attempts"][0]["error_message"] == "лимит итераций"
    assert context["checkpoint"] is not None
    assert context["checkpoint"]["status"] == "limit_hit"
    assert context["messages"] == MESSAGES
    assert len(context["results"]) == 1
    assert "ubsoft.ru" in context["results"][0]["title"]
    assert context["insights"] and "ubsoft.ru" in context["insights"][0]["content"]


def test_build_resume_context_unknown_task(db_path):
    import pytest

    from memory.resume import build_resume_context

    with pytest.raises(ValueError):
        build_resume_context(999, db_path=db_path)


async def test_resume_continues_from_checkpoint_messages(monkeypatch, tmp_path):
    """agent_loop(resume_task_id=...) стартует с messages чекпоинта, а не с чистого листа (I6)."""
    from memory.checkpoints import CheckpointManager
    from memory.task_tracker import TaskTracker
    from tests.test_checkpoints import _completion_final, _patch_agent_env

    main, db_file = _patch_agent_env(monkeypatch, tmp_path, [])
    tracker = TaskTracker(db_path=db_file)
    task_id = tracker.create_task("old-session", "Анализ выдачи по ubsoft.ru")
    CheckpointManager(db_path=db_file).save_checkpoint(
        "old-session", MESSAGES, task_id=task_id, iteration=2, status="limit_hit"
    )

    captured: list[list[dict]] = []

    async def fake_create_completion(messages, tools=None, tool_choice="auto", **kwargs):
        captured.append(list(messages))
        return _completion_final("Продолжение готово.")

    monkeypatch.setattr(main.llm_provider, "create_completion", fake_create_completion)

    result = await main.agent_loop("Продолжи анализ выдачи", "new-session", resume_task_id=task_id)

    assert result == "Продолжение готово."
    assert captured, "LLM не вызывался"
    first_call_messages = captured[0]
    # Не system+user, а весь ход работы из чекпоинта — прежние tool-результаты на месте
    assert len(first_call_messages) > 2
    tool_messages = [m for m in first_call_messages if m.get("role") == "tool"]
    assert tool_messages, "в первом вызове LLM нет прежних tool-результатов"
    assert any("выдача по ubsoft.ru" in m["content"] for m in tool_messages)
    assert first_call_messages[-1] == {"role": "user", "content": "Продолжи анализ выдачи"}


def test_unfinished_tasks_found_across_sessions(db_path):
    """Задача сессии `old` видна функции списка незавершённых, вызванной из `new` (регрессия к инциденту)."""
    from memory.resume import list_unfinished_tasks
    from memory.task_tracker import TaskTracker

    TaskTracker(db_path=db_path).create_task("old", "Анализ ubsoft.ru")

    tasks = list_unfinished_tasks(db_path=db_path)

    assert [t["description"] for t in tasks] == ["Анализ ubsoft.ru"]
    assert tasks[0]["status"] == "in_progress"


async def test_task_resume_tool_dispatch(db_path, monkeypatch):
    """dispatch_tool_use('task', 'resume') возвращает контекст; неизвестный id — структурированную ошибку."""
    import main as main_module
    import tools.task_tools as task_tools_module
    from memory.task_tracker import TaskTracker

    task_id = _prepare_task_state(db_path)
    tracker = TaskTracker(db_path=db_path)
    monkeypatch.setattr(task_tools_module, "get_task_tracker", lambda: tracker)

    result = await main_module.dispatch_tool_use(
        "task", "resume", {"task_id": task_id}, session_id="new"
    )

    assert result.get("success") is True, result
    assert result["context"]["task"]["id"] == task_id
    assert result["context"]["messages"] == MESSAGES

    missing = await main_module.dispatch_tool_use(
        "task", "resume", {"task_id": 999}, session_id="new"
    )

    assert missing.get("success") is False
    assert "999" in missing.get("error", "")


def test_cli_resume_flag():
    """Разбор аргументов --resume без реального запуска цикла."""
    from main import parse_args

    assert parse_args([]).resume is None
    assert parse_args(["--resume"]).resume is True
    assert parse_args(["--resume", "7"]).resume == 7
    assert parse_args(["--no-interactive"]).no_interactive is True


async def test_resolve_resume_task_bare_flag_chooses_from_list(db_path, monkeypatch):
    """--resume без id выбирает задачу из списка, а не возвращает True (True == 1 в Python)."""
    import main as main_module
    from memory.task_tracker import TaskTracker

    tracker = TaskTracker(db_path=db_path)
    task_id = tracker.create_task("old", "Анализ ubsoft.ru")
    monkeypatch.setattr(
        main_module, "list_unfinished_tasks", lambda: tracker.get_incomplete_tasks(None)
    )

    async def fake_input(prompt=""):
        return str(task_id)

    monkeypatch.setattr(main_module.user_input, "get_input", fake_input)

    chosen = await main_module._resolve_resume_task(True, interactive=True)
    assert chosen == task_id
    assert chosen is not True

    # Явный TASK_ID проходит как есть
    assert await main_module._resolve_resume_task(7, interactive=False) == 7

    # Пустой ответ — новая сессия
    async def empty_input(prompt=""):
        return ""

    monkeypatch.setattr(main_module.user_input, "get_input", empty_input)
    assert await main_module._resolve_resume_task(True, interactive=True) is None
