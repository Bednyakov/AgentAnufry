"""Тесты единой схемы БД и миграций (memory/schema.py, инвариант I8)."""

import sqlite3

import pytest

ALL_TABLES = {
    "facts",
    "conversations",
    "skill_memory",
    "tasks",
    "task_attempts",
    "task_insights",
    "task_results",
    "session_checkpoints",
    "schema_migrations",
}


def _tables(db_path: str) -> set[str]:
    conn = sqlite3.connect(db_path)
    rows = conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
    conn.close()
    return {row[0] for row in rows}


def _columns(db_path: str, table: str) -> set[str]:
    conn = sqlite3.connect(db_path)
    cols = {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}
    conn.close()
    return cols


def test_init_db_creates_all_tables(db_path):
    from memory.schema import init_db

    init_db(db_path)
    assert ALL_TABLES <= _tables(db_path)


def test_init_db_is_idempotent(db_path):
    from memory.schema import init_db

    init_db(db_path)
    tables_before = _tables(db_path)
    init_db(db_path)
    assert _tables(db_path) == tables_before


def test_init_db_migrates_legacy_db(db_path):
    """Старая БД: facts без embedding_model/embedding_dim + пустая conversations."""
    from memory.schema import init_db

    conn = sqlite3.connect(db_path)
    conn.executescript(
        """
        CREATE TABLE facts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            content TEXT NOT NULL,
            category TEXT,
            importance INTEGER DEFAULT 5,
            embedding BLOB,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            last_accessed TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            access_count INTEGER DEFAULT 0,
            metadata TEXT
        );
        CREATE TABLE conversations (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            session_id TEXT,
            role TEXT NOT NULL,
            content TEXT NOT NULL,
            importance INTEGER DEFAULT 3,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            metadata TEXT
        );
        """
    )
    conn.execute(
        "INSERT INTO facts (content, category, importance) VALUES (?, ?, ?)",
        ("legacy-факт", "general", 7),
    )
    conn.commit()
    conn.close()

    init_db(db_path)

    # Недостающие таблицы добавлены
    assert ALL_TABLES <= _tables(db_path)
    # Недостающие колонки добавлены
    assert {"embedding_model", "embedding_dim"} <= _columns(db_path, "facts")
    # Существующие строки фактов на месте
    conn = sqlite3.connect(db_path)
    rows = conn.execute("SELECT content, importance FROM facts").fetchall()
    conn.close()
    assert rows == [("legacy-факт", 7)]


def test_schema_migrations_recorded(db_path):
    from memory.schema import init_db

    init_db(db_path)
    conn = sqlite3.connect(db_path)
    versions = [row[0] for row in conn.execute("SELECT version FROM schema_migrations")]
    conn.close()
    assert versions  # есть применённые версии
    assert 1 in versions
    assert 2 in versions


def test_task_results_foreign_key_to_tasks(db_path):
    from memory.schema import init_db
    from memory.task_results import TaskResultsManager
    from memory.task_tracker import TaskTracker

    init_db(db_path)
    tracker = TaskTracker(db_path=db_path)
    results = TaskResultsManager(db_path=db_path)

    # Несуществующий task_id отклоняется настоящим FK
    with pytest.raises(sqlite3.IntegrityError):
        results.save_result(
            session_id="s1",
            result_type="search_results",
            content={"urls": []},
            task_id=999,
        )

    # Существующий task_id проходит
    task_id = tracker.create_task("s1", "Анализ выдачи")
    result_id = results.save_result(
        session_id="s1",
        result_type="search_results",
        content={"urls": ["https://example.com"]},
        task_id=task_id,
    )
    assert results.get_result(result_id) is not None

    # ON DELETE SET NULL: удаление задачи обнуляет ссылку, результат остаётся
    conn = sqlite3.connect(db_path)
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("DELETE FROM tasks WHERE id = ?", (task_id,))
    conn.commit()
    row = conn.execute("SELECT task_id FROM task_results WHERE id = ?", (result_id,)).fetchone()
    conn.close()
    assert row == (None,)
