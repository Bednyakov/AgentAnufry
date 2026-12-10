"""T006: поверхность инструментов и диспетчер — слэш-алиасы и дружелюбные ошибки."""

import json
import sqlite3


def _query(db_path: str, sql: str, params: tuple = ()) -> list[tuple]:
    conn = sqlite3.connect(db_path)
    try:
        return conn.execute(sql, params).fetchall()
    finally:
        conn.close()


async def test_memory_search_alias_dispatches(db_path, monkeypatch):
    """execute_tool('memory/search', ...) доходит до того же обработчика, что и tool_use(memory, search)."""
    import main as main_module
    from memory.manager import MemoryManager
    from memory.task_lifecycle import TaskLifecycle

    calls: list[tuple] = []

    async def fake_search_facts(self, query, limit=5, **kwargs):
        calls.append((query, limit))
        return [
            {
                "content": "факт про ubsoft.ru",
                "category": "general",
                "importance": 5,
                "similarity": 0.91,
            }
        ]

    monkeypatch.setattr(MemoryManager, "search_facts", fake_search_facts)
    monkeypatch.setattr(main_module, "get_memory_manager", lambda: MemoryManager(db_path=db_path))
    monkeypatch.setattr(main_module, "get_task_lifecycle", lambda: TaskLifecycle(db_path=db_path))

    alias_result = await main_module.execute_tool("memory/search", {"query": "ubsoft.ru"}, "sess-m")
    canonical_result = await main_module.execute_tool(
        "tool_use",
        {"category": "memory", "action": "search", "params": {"query": "ubsoft.ru"}},
        "sess-m",
    )

    assert alias_result == canonical_result
    assert alias_result["success"] is True
    assert len(calls) == 2, f"обе формы должны дойти до search_facts, вызовы: {calls}"


async def test_task_create_alias(db_path, monkeypatch):
    """task/create создаёт задачу во временной БД."""
    import main as main_module
    import tools.task_tools as task_tools
    from memory.task_lifecycle import TaskLifecycle
    from memory.task_tracker import TaskTracker

    monkeypatch.setattr(task_tools, "_task_tracker", TaskTracker(db_path=db_path))
    monkeypatch.setattr(main_module, "get_task_lifecycle", lambda: TaskLifecycle(db_path=db_path))

    result = await main_module.execute_tool(
        "task/create", {"description": "Проанализировать выдачу Google"}, "sess-t"
    )

    assert result["success"] is True, result
    rows = _query(db_path, "SELECT session_id, description, status FROM tasks")
    assert rows == [("sess-t", "Проанализировать выдачу Google", "in_progress")]


async def test_result_save_alias(db_path, monkeypatch):
    """result/save пишет результат во временную БД."""
    import main as main_module
    import tools.result_tools as result_tools
    from memory.task_lifecycle import TaskLifecycle
    from memory.task_results import TaskResultsManager

    monkeypatch.setattr(result_tools, "_results_manager", TaskResultsManager(db_path=db_path))
    monkeypatch.setattr(main_module, "get_task_lifecycle", lambda: TaskLifecycle(db_path=db_path))

    result = await main_module.execute_tool(
        "result/save",
        {
            "result_type": "search_results",
            "content": {"urls": ["https://example.com"]},
            "title": "Выдача Google",
        },
        "sess-r",
    )

    assert result["success"] is True, result
    rows = _query(db_path, "SELECT session_id, result_type, title, content FROM task_results")
    assert len(rows) == 1
    session_id, result_type, title, content_json = rows[0]
    assert (session_id, result_type, title) == ("sess-r", "search_results", "Выдача Google")
    assert json.loads(content_json) == {"urls": ["https://example.com"]}


async def test_unknown_tool_returns_hint():
    """Неизвестное имя возвращает error + hint + closest с ближайшими правильными формами."""
    import main as main_module

    result = await main_module.execute_tool("memory/searh", {}, "sess-h")

    assert "error" in result
    assert "hint" in result
    assert result["hint"]
    assert "Доступные формы" in result["hint"]
    assert "memory/search" in result["closest"]
    assert 1 <= len(result["closest"]) <= 3


def test_catalog_lists_aliases():
    """Каталог и SYSTEM_PROMPT перечисляют слэш-алиасы и канонический tool_use."""
    import main as main_module
    from tools.registry import get_tool_catalog

    catalog = get_tool_catalog()
    for name in ("memory/search", "task/create", "result/save"):
        assert name in catalog, f"{name} отсутствует в каталоге"
        assert name in main_module.SYSTEM_PROMPT, f"{name} отсутствует в SYSTEM_PROMPT"
    assert "tool_use" in catalog
    assert "tool_use" in main_module.SYSTEM_PROMPT


def test_prompt_examples_are_valid_json():
    """Примеры вызовов инструментов в SYSTEM_PROMPT — корректный JSON."""
    import main as main_module

    example_lines = [
        line.strip()
        for line in main_module.SYSTEM_PROMPT.splitlines()
        if line.strip().startswith('{"')
    ]
    assert example_lines, "в SYSTEM_PROMPT нет JSON-примеров вызовов"
    for line in example_lines:
        parsed = json.loads(line)
        assert "name" in parsed and "arguments" in parsed, f"некорректный пример: {line}"


async def test_slash_and_tool_use_are_equivalent(db_path, monkeypatch):
    """Пара «алиас / tool_use» даёт один и тот же эффект (result/save vs tool_use('result','save'))."""
    import main as main_module
    import tools.result_tools as result_tools
    from memory.task_lifecycle import TaskLifecycle
    from memory.task_results import TaskResultsManager

    monkeypatch.setattr(result_tools, "_results_manager", TaskResultsManager(db_path=db_path))
    monkeypatch.setattr(main_module, "get_task_lifecycle", lambda: TaskLifecycle(db_path=db_path))

    params = {
        "result_type": "search_results",
        "content": {"urls": ["https://example.com"]},
        "title": "Эквивалент",
    }
    alias_result = await main_module.execute_tool("result/save", dict(params), "sess-eq")
    canonical_result = await main_module.execute_tool(
        "tool_use",
        {"category": "result", "action": "save", "params": dict(params)},
        "sess-eq",
    )

    assert alias_result["success"] == canonical_result["success"] is True
    assert set(alias_result) == set(canonical_result)

    rows = _query(
        db_path,
        "SELECT session_id, result_type, title, content, task_id FROM task_results ORDER BY id",
    )
    assert len(rows) == 2
    assert rows[0] == rows[1], f"эффект алиаса и tool_use должен совпадать: {rows}"
