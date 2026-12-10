"""Тесты схемы БД памяти: факты, диалоги, навыки."""

import sqlite3


def _tables(db_path: str) -> set[str]:
    conn = sqlite3.connect(db_path)
    rows = conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
    conn.close()
    return {row[0] for row in rows}


def test_memory_manager_creates_core_tables(db_path):
    from memory.manager import MemoryManager

    MemoryManager(db_path=db_path)
    tables = _tables(db_path)
    assert {"facts", "conversations", "skill_memory"} <= tables


def test_facts_schema_columns(db_path):
    from memory.manager import MemoryManager

    MemoryManager(db_path=db_path)
    conn = sqlite3.connect(db_path)
    columns = {row[1] for row in conn.execute("PRAGMA table_info(facts)")}
    conn.close()
    assert {
        "id",
        "content",
        "category",
        "importance",
        "embedding",
        "embedding_model",
        "embedding_dim",
    } <= columns


def test_conversations_schema_columns(db_path):
    from memory.manager import MemoryManager

    MemoryManager(db_path=db_path)
    conn = sqlite3.connect(db_path)
    columns = {row[1] for row in conn.execute("PRAGMA table_info(conversations)")}
    conn.close()
    assert {"id", "session_id", "role", "content", "importance", "created_at"} <= columns


def test_recent_conversations_reads_rows_without_llm(db_path):
    """Чтение истории диалогов не должно требовать вызовов LLM."""
    from memory.manager import MemoryManager

    manager = MemoryManager(db_path=db_path)
    conn = sqlite3.connect(db_path)
    conn.execute(
        "INSERT INTO conversations (session_id, role, content, importance) VALUES (?, ?, ?, ?)",
        ("s1", "user", "сделай анализ", 6),
    )
    conn.commit()
    conn.close()

    recent = manager.get_recent_conversations("s1", limit=5, min_importance=4)
    assert len(recent) == 1
    assert recent[0]["content"] == "сделай анализ"


def test_get_recent_conversations_is_session_scoped(db_path):
    """Ограничение самого метода: он видит только текущую сессию и остаётся
    таким намеренно. Кросс-сессионный поиск выполняется через memory.recall
    (T004, инвариант I5) и не зависит от этого метода.
    """
    from memory.manager import MemoryManager

    manager = MemoryManager(db_path=db_path)
    conn = sqlite3.connect(db_path)
    conn.execute(
        "INSERT INTO conversations (session_id, role, content, importance) VALUES (?, ?, ?, ?)",
        ("old-session", "user", "задача про ubsoft.ru", 6),
    )
    conn.commit()
    conn.close()

    recent = manager.get_recent_conversations("new-session", limit=5, min_importance=4)
    assert recent == []
