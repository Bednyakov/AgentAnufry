"""T008: сквозной сценарий восстановления после инцидента 2026-12-10 (приёмочный e2e).

Воспроизводит инцидент как сценарий: задача про ubsoft.ru → фиктивные выдачи Google →
принудительный обрыв (бюджет LLM) → «рестарт» (новые менеджеры, новая сессия) →
recall/незавершённые находят задачу → resume с последнего чекпоинта → финальный анализ
на основе сохранённых промежуточных результатов. Всё с моками LLM/браузера, без сети,
на временной БД (не зависит от ~/.env, токенов и memory/agent_memory.db).
"""

import json
import sqlite3
from types import SimpleNamespace

import pytest

# Фиктивная выдача Google: ubisoft.com присутствует, ubsoft.ru — нет (по мотивам инцидента).
SERP_FIXTURE = {
    "success": True,
    "results": [
        {
            "title": "Ubisoft — официальный сайт",
            "url": "https://ubisoft.com",
            "snippet": "Игры, поддержка, магазин Ubisoft",
        },
        {
            "title": "Assassin's Creed — Ubisoft",
            "url": "https://store.ubisoft.com",
            "snippet": "Каталог игр Ubisoft",
        },
    ],
    "count": 2,
    "note": "Сайт ubsoft.ru в выдаче отсутствует",
}

EXTRACT_FIXTURE = {
    "success": True,
    "content": (
        "Ubisoft Entertainment — крупный разработчик игр, домен ubisoft.com, "
        "высокая посещаемость и сильный брендовый трафик."
    ),
}

FINAL_ANALYSIS = (
    "Анализ завершён: в выдаче Google присутствует ubisoft.com (ubisoft.com, "
    "store.ubisoft.com), сайт ubsoft.ru в выдаче отсутствует. SEO-продвижение "
    "ubsoft.ru рядом с ubisoft.com в текущей выдаче нереально."
)

USER_TASK = (
    "сделай анализ: есть ли в выдаче Google сайт ubsoft.ru и реально ли его "
    "SEO-продвижение рядом с популярным ubisoft.com"
)

USER_RESUME = "Продолжи анализ выдачи по ubsoft.ru и заверши задачу"


def _query(db_path: str, sql: str, params: tuple = ()) -> list[tuple]:
    conn = sqlite3.connect(db_path)
    try:
        return conn.execute(sql, params).fetchall()
    finally:
        conn.close()


def _tool_call(name: str, arguments: dict, call_id: str = "call-1") -> SimpleNamespace:
    return SimpleNamespace(
        id=call_id,
        function=SimpleNamespace(name=name, arguments=json.dumps(arguments, ensure_ascii=False)),
    )


def _completion_with(calls: list[SimpleNamespace]) -> SimpleNamespace:
    message = SimpleNamespace(content="", tool_calls=list(calls))
    return SimpleNamespace(choices=[SimpleNamespace(message=message)], usage=None)


def _completion_final(text: str) -> SimpleNamespace:
    message = SimpleNamespace(content=text, tool_calls=None)
    return SimpleNamespace(choices=[SimpleNamespace(message=message)], usage=None)


def _search_call(query: str, call_id: str = "call-1") -> SimpleNamespace:
    """Прямой слэш-алиас browser/search_google (T006)."""
    return _tool_call("browser/search_google", {"query": query}, call_id)


def _extract_call(url: str, call_id: str = "call-1") -> SimpleNamespace:
    """Прямой слэш-алиас browser/extract_content (T006)."""
    return _tool_call("browser/extract_content", {"url": url}, call_id)


def _patch_e2e_env(monkeypatch, db_file):
    """Окружение e2e: скриптованный LLM, фиктивный браузер, реальные менеджеры на tmp-БД.

    Не трогает настоящую memory/agent_memory.db и сеть: память пишется во tmp-БД,
    классификатор важности и эмбеддинги отключены.
    """
    import main
    import tools.result_tools as result_tools
    from memory.checkpoints import CheckpointManager
    from memory.manager import MemoryManager
    from memory.task_lifecycle import TaskLifecycle
    from memory.task_results import TaskResultsManager

    db_path = str(db_file)
    captured: list[list[dict]] = []
    script: list = []

    async def fake_create_completion(messages, tools=None, tool_choice="auto", **kwargs):
        captured.append([dict(message) for message in messages])
        outcome = script.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    memory = MemoryManager(db_path=db_path)
    memory.classifier_enabled = False  # эвристика без LLM (I7)

    async def _no_embeddings(text):
        return []

    monkeypatch.setattr(memory, "_get_embedding", _no_embeddings)

    results = TaskResultsManager(db_path=db_path)
    lifecycle = TaskLifecycle(db_path=db_path)

    monkeypatch.setattr(main.llm_provider, "create_completion", fake_create_completion)
    monkeypatch.setattr(main, "get_memory_manager", lambda: memory)
    monkeypatch.setattr(main, "get_results_manager", lambda: results)
    monkeypatch.setattr(main, "get_checkpoint_manager", lambda: CheckpointManager(db_path=db_path))
    monkeypatch.setattr(main, "get_task_lifecycle", lambda: lifecycle)
    monkeypatch.setattr(result_tools, "_results_manager", results)

    async def fake_search_google(query):
        return {**SERP_FIXTURE, "query": query}

    async def fake_extract_content(url, selectors=None):
        return {**EXTRACT_FIXTURE, "url": url}

    monkeypatch.setattr(main, "browser_search_google", fake_search_google)
    monkeypatch.setattr(main, "browser_extract_content", fake_extract_content)

    return SimpleNamespace(
        main=main,
        db_path=db_path,
        script=script,
        captured=captured,
        lifecycle=lifecycle,
        memory=memory,
        results=results,
    )


async def test_incident_recovery_e2e(monkeypatch, tmp_path):
    """Полный сценарий инцидента: обрыв → рестарт → recall → resume → анализ (T008, п.1)."""
    import llm.budget as budget_module
    from memory.checkpoints import CheckpointManager
    from memory.recall import recall
    from memory.resume import build_resume_context, list_unfinished_tasks
    from memory.task_results import TaskResultsManager
    from memory.task_tracker import TaskTracker

    env = _patch_e2e_env(monkeypatch, tmp_path / "e2e_memory.db")

    # --- Шаг 1. Пользователь даёт задачу; мок-LLM зовёт браузерные инструменты;
    # работа принудительно обрывается исчерпанием бюджета LLM (как в инциденте). ---
    budget_module.reset_request_budget(2)  # ровно 2 запроса, третий — исчерпание
    env.script[:] = [
        _completion_with([_search_call("ubsoft.ru SEO продвижение")]),
        _completion_with([_extract_call("https://ubisoft.com")]),
    ]

    result = await env.main.agent_loop(USER_TASK, "sess-incident")

    assert isinstance(result, dict) and result["status"] == "limit_hit"
    assert result["checkpoint_id"] is not None
    task_id = result["task_id"]
    assert task_id is not None

    # --- Шаг 2. После обрыва: задача, промежуточные выдачи, чекпоинт limit_hit, попытка. ---
    tasks = _query(env.db_path, "SELECT description, status FROM tasks WHERE id = ?", (task_id,))
    assert tasks == [(USER_TASK[:200], "in_progress")]

    saved = _query(
        env.db_path,
        "SELECT task_id, result_type, content FROM task_results ORDER BY id",
    )
    assert len(saved) == 2, "промежуточные выдачи не автосохранились (I4)"
    assert {row[1] for row in saved} == {"browser_search_google", "browser_extract_content"}
    assert all(row[0] == task_id for row in saved)
    search_content = json.loads(saved[0][2])
    assert "https://ubisoft.com" in json.dumps(search_content, ensure_ascii=False)
    assert "ubsoft.ru" not in json.dumps(
        [r["url"] for r in search_content["results"]], ensure_ascii=False
    )

    checkpoints = CheckpointManager(db_path=env.db_path).list_checkpoints_for_task(task_id)
    assert [c["status"] for c in checkpoints] == ["in_progress", "in_progress", "limit_hit"]
    assert len(checkpoints[-1]["messages"]) >= 2 + 2 * 2  # system+user и 2 раунда инструментов

    attempts = _query(env.db_path, "SELECT success, actions_taken FROM task_attempts")
    assert len(attempts) == 1 and attempts[0][0] == 0
    assert "search_google" in attempts[0][1]

    # --- Шаг 3. «Рестарт»: новые менеджеры, новая сессия; recall и список незавершённых
    # находят задачу (регрессия к «я не помню задачу»). ---
    fresh_tracker = TaskTracker(db_path=env.db_path)
    fresh_checkpoints = CheckpointManager(db_path=env.db_path)
    fresh_results = TaskResultsManager(db_path=env.db_path)
    assert fresh_tracker.get_task(task_id) is not None

    hits = await recall("ubsoft.ru выдаче Google анализ", db_path=env.db_path)
    assert any("ubsoft.ru" in hit["content"] for hit in hits), "recall не нашёл задачу"
    assert any(hit["source"] == "tasks" for hit in hits)

    unfinished = list_unfinished_tasks(db_path=env.db_path)
    assert task_id in [t["id"] for t in unfinished]

    context = build_resume_context(task_id, db_path=env.db_path)
    assert context["messages"], "чекпоинт не отдал messages для resume"
    assert context["results"], "сохранённые результаты недоступны для resume"

    # --- Шаг 4. Resume: agent_loop продолжает с последнего чекпоинта; мок-LLM завершает
    # работу (ещё один инструмент + ответ-анализ); статус задачи → completed. ---
    budget_module.reset_request_budget(5)  # новый процесс — новый бюджет
    env.script[:] = [
        _completion_with([_extract_call("https://ubisoft.com", call_id="call-r1")]),
        _completion_final(FINAL_ANALYSIS),
    ]

    final_answer = await env.main.agent_loop(USER_RESUME, "sess-restart", resume_task_id=task_id)

    assert final_answer == FINAL_ANALYSIS
    rows = _query(env.db_path, "SELECT status FROM tasks WHERE id = ?", (task_id,))
    assert rows == [("completed",)]
    attempts = _query(
        env.db_path, "SELECT success FROM task_attempts WHERE task_id = ?", (task_id,)
    )
    assert len(attempts) == 2 and attempts[-1][0] == 1

    # Новые результаты во время resume привязаны к возобновлённой задаче (I4)
    saved = _query(env.db_path, "SELECT task_id, result_type FROM task_results ORDER BY id")
    assert len(saved) == 3
    assert all(row[0] == task_id for row in saved), (
        "результаты, полученные при resume, не привязаны к возобновлённой задаче"
    )

    # --- Шаг 5. Итоговый ответ опирается на сохранённые промежуточные результаты:
    # данные фикстур видны и в task_results, и в сообщениях, которые получил LLM. ---
    assert "ubisoft.com" in final_answer and "ubsoft.ru" in final_answer

    contents = [
        json.loads(row[0]) for row in _query(env.db_path, "SELECT content FROM task_results")
    ]
    all_content = json.dumps(contents, ensure_ascii=False)
    assert "https://store.ubisoft.com" in all_content

    resume_prompt_dump = json.dumps(env.captured[-2], ensure_ascii=False)
    assert "https://ubisoft.com" in resume_prompt_dump, (
        "сохранённые промежуточные результаты не дошли до LLM при resume"
    )

    # Чекпоинт resume-сессии завершён, история цикла не потеряна
    resumed = fresh_checkpoints.load_latest_checkpoint("sess-restart")
    assert resumed is not None and resumed["status"] == "completed"
    assert fresh_results.get_task_results(task_id)


async def test_incident_regression_guards(monkeypatch, tmp_path, db_path):
    """Короткие проверки-инварианты инцидента (T008, «Тесты»):
    1) ни один выход из agent_loop не оставляет пустым task_results при наличии tool-вызовов;
    2) recall находит задачу из другой сессии.
    """
    import llm.budget as budget_module
    from memory.recall import recall
    from memory.task_tracker import TaskTracker

    # Инвариант 1: все пути выхода (completed / limit_hit / budget / error) сохраняют результаты.
    for exit_mode in ("completed", "limit_hit", "budget", "error"):
        env = _patch_e2e_env(monkeypatch, tmp_path / f"guard_{exit_mode}.db")
        # Сброс лимитов между режимами: состояние предыдущего шага не должно протекать
        monkeypatch.setattr(env.main, "MAX_ITERATIONS", 40)
        budget_module.reset_request_budget(10)
        tool_round = _completion_with([_search_call("ubsoft.ru")])

        if exit_mode == "completed":
            env.script[:] = [tool_round, _completion_final("Готово.")]
            assert await env.main.agent_loop(USER_TASK, "sess-guard") == "Готово."
        elif exit_mode == "limit_hit":
            monkeypatch.setattr(env.main, "MAX_ITERATIONS", 1)
            env.script[:] = [tool_round]
            assert (await env.main.agent_loop(USER_TASK, "sess-guard"))["status"] == "limit_hit"
        elif exit_mode == "budget":
            budget_module.reset_request_budget(1)
            env.script[:] = [tool_round]
            assert (await env.main.agent_loop(USER_TASK, "sess-guard"))["status"] == "limit_hit"
        else:  # error
            env.script[:] = [tool_round, RuntimeError("LLM упал")]
            with pytest.raises(RuntimeError, match="LLM упал"):
                await env.main.agent_loop(USER_TASK, "sess-guard")

        rows = _query(env.db_path, "SELECT result_type, task_id FROM task_results")
        assert rows, f"exit_mode={exit_mode}: tool-вызовы были, а task_results пуст"
        assert any(row[0] == "browser_search_google" for row in rows)
        assert all(row[1] is not None for row in rows)

    # Инвариант 2: recall находит задачу, созданную в другой сессии.
    TaskTracker(db_path=db_path).create_task(
        "sess-past", "Анализ выдачи Google: есть ли ubsoft.ru рядом с ubisoft.com"
    )
    hits = await recall("ubsoft.ru выдаче Google", db_path=db_path)
    assert any(hit["source"] == "tasks" and "ubsoft.ru" in hit["content"] for hit in hits)
