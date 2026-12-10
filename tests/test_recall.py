"""Кросс-сессионный recall: поиск по всем источникам памяти (T004, инвариант I5)."""

import sqlite3

from memory.schema import init_db


def _insert_conversation(
    db_path: str, session_id: str, role: str, content: str, importance: int = 6
):
    init_db(db_path)
    conn = sqlite3.connect(db_path)
    conn.execute(
        "INSERT INTO conversations (session_id, role, content, importance) VALUES (?, ?, ?, ?)",
        (session_id, role, content, importance),
    )
    conn.commit()
    conn.close()


def _insert_task(db_path: str, session_id: str, description: str, status: str = "in_progress"):
    init_db(db_path)
    conn = sqlite3.connect(db_path)
    conn.execute(
        "INSERT INTO tasks (session_id, description, status) VALUES (?, ?, ?)",
        (session_id, description, status),
    )
    conn.commit()
    conn.close()


def _insert_task_result(db_path: str, session_id: str, content: str, title: str | None = None):
    init_db(db_path)
    conn = sqlite3.connect(db_path)
    conn.execute(
        "INSERT INTO task_results (session_id, result_type, title, content) VALUES (?, ?, ?, ?)",
        (session_id, "search_results", title, content),
    )
    conn.commit()
    conn.close()


async def test_recall_finds_conversation_from_other_session(db_path):
    """Ключевой сценарий инцидента: задача из чужой сессии находится из новой (I5)."""
    from memory.recall import recall

    _insert_conversation(
        db_path, "old", "user", "проанализируй выдачу: ubsoft.ru рядом с ubisoft.com"
    )

    # Вызов из новой сессии: session_id не задан — ищем по всем сессиям.
    results = await recall("ubsoft.ru выдача", db_path=db_path)

    found = [r for r in results if r["source"] == "conversations" and "ubsoft.ru" in r["content"]]
    assert found, f"сообщение из сессии 'old' не найдено: {results}"


async def test_recall_covers_tasks_and_results(db_path):
    """Записи в tasks и task_results находятся тем же вызовом recall."""
    from memory.recall import recall

    _insert_task(db_path, "old", "Анализ SEO продвижения ubsoft.ru")
    _insert_task_result(db_path, "old", "выдача Google: позиции ubsoft.ru", title="Поиск ubsoft")

    results = await recall("ubsoft.ru", db_path=db_path)

    sources = {r["source"] for r in results}
    assert "tasks" in sources, f"tasks не найдены: {results}"
    assert "task_results" in sources, f"task_results не найдены: {results}"


async def test_recall_without_embeddings_falls_back_to_keywords(db_path, monkeypatch):
    """Graceful degradation: сбой эмбеддингов → keyword-поиск, а не пустой список."""
    from memory.manager import MemoryManager
    from memory.recall import RecallEngine

    async def _broken_embedding(self, text):
        return None

    monkeypatch.setattr(MemoryManager, "_get_embedding", _broken_embedding)

    manager = MemoryManager(db_path=db_path)
    engine = RecallEngine(db_path=db_path, memory_manager=manager)
    _insert_conversation(db_path, "old", "user", "проанализируй выдачу: ubsoft.ru")

    results = await engine.recall("ubsoft.ru", limit=10)

    assert results, "recall при недоступных эмбеддингах не должен возвращать пустоту"
    assert any("ubsoft.ru" in r["content"] for r in results)
    assert all(r["score"] > 0 for r in results)


async def test_recall_results_have_source_and_score(db_path):
    """Структура элементов результата: source, id, content, score, created_at."""
    from memory.recall import recall

    _insert_conversation(db_path, "old", "user", "проанализируй выдачу: ubsoft.ru")
    _insert_task(db_path, "old", "Анализ продвижения ubsoft.ru")

    results = await recall("ubsoft.ru", db_path=db_path)

    assert results
    for item in results:
        assert {"source", "id", "content", "score", "created_at"} <= set(item)
        assert item["source"] in {"facts", "conversations", "tasks", "task_results"}
        assert isinstance(item["score"], float)
        assert item["score"] > 0


async def test_memory_recall_tool_dispatch(db_path, monkeypatch):
    """dispatch_tool_use('memory', 'recall') возвращает форматированный результат."""
    import main as main_module
    from memory.manager import MemoryManager

    async def _broken_embedding(self, text):
        return None

    monkeypatch.setattr(MemoryManager, "_get_embedding", _broken_embedding)

    manager = MemoryManager(db_path=db_path)
    _insert_conversation(db_path, "old", "user", "проанализируй выдачу: ubsoft.ru")
    monkeypatch.setattr(main_module, "get_memory_manager", lambda: manager)

    result = await main_module.dispatch_tool_use(
        "memory", "recall", {"query": "ubsoft.ru"}, session_id="new"
    )

    assert result.get("success") is True, result
    assert result.get("count", 0) >= 1
    assert any("ubsoft.ru" in r["content"] for r in result["results"])


async def test_build_context_prompt_includes_cross_session_context(db_path, monkeypatch):
    """build_context_prompt подмешивает кросс-сессионный контекст (критерий приёмки)."""
    from memory.manager import MemoryManager

    async def _broken_embedding(self, text):
        return None

    monkeypatch.setattr(MemoryManager, "_get_embedding", _broken_embedding)

    manager = MemoryManager(db_path=db_path)
    _insert_conversation(db_path, "old", "user", "проанализируй выдачу: ubsoft.ru", importance=6)

    prompt = await manager.build_context_prompt("продолжи анализ выдачи", "new-session")

    assert "ubsoft.ru" in prompt, f"кросс-сессионный контекст не попал в промпт: {prompt!r}"
