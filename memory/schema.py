"""
Единый источник истины схемы БД памяти (инвариант I8).
Все DDL и миграции живут здесь; репозитории не создают таблицы сами.
"""

import sqlite3
from collections.abc import Callable
from pathlib import Path

SCHEMA_VERSION = 2

SCHEMA_MIGRATIONS_DDL = """
CREATE TABLE IF NOT EXISTS schema_migrations (
    version INTEGER PRIMARY KEY,
    applied_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
"""

V1_TABLES_SQL = """
CREATE TABLE IF NOT EXISTS facts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    content TEXT NOT NULL,
    category TEXT,
    importance INTEGER DEFAULT 5,
    embedding BLOB,
    embedding_model TEXT,
    embedding_dim INTEGER,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    last_accessed TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    access_count INTEGER DEFAULT 0,
    metadata TEXT
);

CREATE TABLE IF NOT EXISTS conversations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT,
    role TEXT NOT NULL,
    content TEXT NOT NULL,
    importance INTEGER DEFAULT 3,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    metadata TEXT
);

CREATE TABLE IF NOT EXISTS skill_memory (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    skill_name TEXT NOT NULL,
    usage_context TEXT,
    result TEXT,
    success BOOLEAN,
    embedding BLOB,
    embedding_model TEXT,
    embedding_dim INTEGER,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    last_used TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    use_count INTEGER DEFAULT 1
);

CREATE TABLE IF NOT EXISTS tasks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT NOT NULL,
    description TEXT NOT NULL,
    status TEXT DEFAULT 'in_progress',
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    completed_at TIMESTAMP,
    metadata TEXT
);

CREATE TABLE IF NOT EXISTS task_attempts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id INTEGER NOT NULL,
    attempt_number INTEGER NOT NULL,
    actions_taken TEXT,
    result TEXT,
    error_message TEXT,
    success BOOLEAN DEFAULT 0,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    context_snapshot TEXT,
    FOREIGN KEY (task_id) REFERENCES tasks(id)
);

CREATE TABLE IF NOT EXISTS task_insights (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id INTEGER NOT NULL,
    insight_type TEXT,
    content TEXT NOT NULL,
    importance INTEGER DEFAULT 5,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (task_id) REFERENCES tasks(id)
);

CREATE TABLE IF NOT EXISTS task_results (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id INTEGER,
    session_id TEXT NOT NULL,
    result_type TEXT NOT NULL,
    title TEXT,
    content TEXT NOT NULL,
    metadata TEXT,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    expires_at TIMESTAMP,
    FOREIGN KEY (task_id) REFERENCES tasks(id) ON DELETE SET NULL
);
"""

V1_INDEXES_SQL = """
CREATE INDEX IF NOT EXISTS idx_facts_importance ON facts(importance);
CREATE INDEX IF NOT EXISTS idx_facts_category ON facts(category);
CREATE INDEX IF NOT EXISTS idx_facts_embedding_model ON facts(embedding_model);
CREATE INDEX IF NOT EXISTS idx_conversations_session ON conversations(session_id);
CREATE INDEX IF NOT EXISTS idx_skill_name ON skill_memory(skill_name);
CREATE INDEX IF NOT EXISTS idx_skill_embedding_model ON skill_memory(embedding_model);
CREATE INDEX IF NOT EXISTS idx_tasks_session ON tasks(session_id);
CREATE INDEX IF NOT EXISTS idx_tasks_status ON tasks(status);
CREATE INDEX IF NOT EXISTS idx_attempts_task ON task_attempts(task_id);
CREATE INDEX IF NOT EXISTS idx_results_task ON task_results(task_id);
CREATE INDEX IF NOT EXISTS idx_results_session ON task_results(session_id);
CREATE INDEX IF NOT EXISTS idx_results_type ON task_results(result_type);
"""

# Колонки, которых может не быть в legacy-БД: (таблица, колонка, тип)
V1_COLUMN_MIGRATIONS: list[tuple[str, str, str]] = [
    ("facts", "embedding_model", "TEXT"),
    ("facts", "embedding_dim", "INTEGER"),
    ("skill_memory", "embedding_model", "TEXT"),
    ("skill_memory", "embedding_dim", "INTEGER"),
]

V2_TABLES_SQL = """
CREATE TABLE IF NOT EXISTS session_checkpoints (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id TEXT NOT NULL,
    task_id INTEGER NULL REFERENCES tasks(id) ON DELETE SET NULL,
    messages_json TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'in_progress',
    iteration INTEGER DEFAULT 0,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
"""

V2_INDEXES_SQL = """
CREATE INDEX IF NOT EXISTS idx_checkpoints_session ON session_checkpoints(session_id);
CREATE INDEX IF NOT EXISTS idx_checkpoints_task ON session_checkpoints(task_id);
"""


def connect(db_path: str | Path) -> sqlite3.Connection:
    """Соединение с БД памяти. PRAGMA foreign_keys обязателен на каждом соединении."""
    conn = sqlite3.connect(db_path)
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def _apply_migration_v1(conn: sqlite3.Connection) -> None:
    conn.executescript(V1_TABLES_SQL)
    alters = []
    for table, column, col_type in V1_COLUMN_MIGRATIONS:
        existing = {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}
        if column not in existing:
            alters.append(f"ALTER TABLE {table} ADD COLUMN {column} {col_type};")
    if alters:
        conn.executescript("\n".join(alters))
    conn.executescript(V1_INDEXES_SQL)


def _apply_migration_v2(conn: sqlite3.Connection) -> None:
    conn.executescript(V2_TABLES_SQL)
    conn.executescript(V2_INDEXES_SQL)


MIGRATIONS: dict[int, Callable[[sqlite3.Connection], None]] = {
    1: _apply_migration_v1,
    2: _apply_migration_v2,
}


def init_db(db_path: str | Path) -> None:
    """Идемпотентная инициализация схемы: применяет недостающие миграции."""
    conn = connect(db_path)
    try:
        conn.executescript(SCHEMA_MIGRATIONS_DDL)
        applied = {row[0] for row in conn.execute("SELECT version FROM schema_migrations")}
        for version in sorted(MIGRATIONS):
            if version > SCHEMA_VERSION or version in applied:
                continue
            MIGRATIONS[version](conn)
            conn.execute("INSERT INTO schema_migrations (version) VALUES (?)", (version,))
        conn.commit()
    finally:
        conn.close()
