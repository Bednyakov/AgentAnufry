"""
Репозиторий чекпоинтов состояния цикла агента (инварианты I1–I2).
Сериализует список сообщений OpenAI-формата в session_checkpoints
и восстанавливает его без участия LLM (паттерн Checkpoint/Resume).
"""

import json
from pathlib import Path
from typing import Any

from memory.schema import connect, init_db

VALID_STATUSES = frozenset({"in_progress", "limit_hit", "error", "completed", "abandoned"})


def _serialize_messages(messages: list[dict[str, Any]]) -> str:
    return json.dumps(messages, ensure_ascii=False, default=str)


def _validate_status(status: str) -> None:
    if status not in VALID_STATUSES:
        raise ValueError(
            f"Неизвестный статус чекпоинта: {status!r}. Допустимые: {sorted(VALID_STATUSES)}"
        )


def _deserialize_messages(messages_json: str) -> list[dict[str, Any]]:
    data = json.loads(messages_json)
    if not isinstance(data, list) or not all(isinstance(item, dict) for item in data):
        raise ValueError("messages_json должна содержать список словарей")
    return data


def _row_to_dict(row: tuple) -> dict[str, Any]:
    return {
        "id": row[0],
        "session_id": row[1],
        "task_id": row[2],
        "messages": _deserialize_messages(row[3]),
        "status": row[4],
        "iteration": row[5],
        "created_at": row[6],
    }


_COLUMNS = "id, session_id, task_id, messages_json, status, iteration, created_at"


class CheckpointManager:
    """Управляет чекпоинтами сессий: сохранение, загрузка, смена статуса."""

    def __init__(self, db_path: str = "memory/agent_memory.db"):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        init_db(self.db_path)

    def save_checkpoint(
        self,
        session_id: str,
        messages: list[dict[str, Any]],
        task_id: int | None = None,
        iteration: int = 0,
        status: str = "in_progress",
    ) -> int:
        """Сохраняет полный ход работы (messages) и возвращает id чекпоинта."""
        _validate_status(status)
        conn = connect(self.db_path)
        cursor = conn.cursor()
        cursor.execute(
            """
            INSERT INTO session_checkpoints (session_id, task_id, messages_json, status, iteration)
            VALUES (?, ?, ?, ?, ?)
            """,
            (session_id, task_id, _serialize_messages(messages), status, iteration),
        )
        checkpoint_id = cursor.lastrowid
        conn.commit()
        conn.close()
        return checkpoint_id

    def load_checkpoint(self, checkpoint_id: int) -> dict[str, Any] | None:
        """Загружает чекпоинт по id; messages десериализуются и валидируются."""
        conn = connect(self.db_path)
        cursor = conn.cursor()
        cursor.execute(f"SELECT {_COLUMNS} FROM session_checkpoints WHERE id = ?", (checkpoint_id,))
        row = cursor.fetchone()
        conn.close()
        return _row_to_dict(row) if row else None

    def load_latest_checkpoint(self, session_id: str) -> dict[str, Any] | None:
        """Загружает последний чекпоинт сессии (для resume после рестарта)."""
        conn = connect(self.db_path)
        cursor = conn.cursor()
        cursor.execute(
            f"SELECT {_COLUMNS} FROM session_checkpoints WHERE session_id = ? ORDER BY id DESC LIMIT 1",
            (session_id,),
        )
        row = cursor.fetchone()
        conn.close()
        return _row_to_dict(row) if row else None

    def list_checkpoints(self, session_id: str) -> list[dict[str, Any]]:
        """Возвращает все чекпоинты сессии в хронологическом порядке."""
        conn = connect(self.db_path)
        cursor = conn.cursor()
        cursor.execute(
            f"SELECT {_COLUMNS} FROM session_checkpoints WHERE session_id = ? ORDER BY id ASC",
            (session_id,),
        )
        rows = cursor.fetchall()
        conn.close()
        return [_row_to_dict(row) for row in rows]

    def list_checkpoints_for_task(self, task_id: int) -> list[dict[str, Any]]:
        """Возвращает все чекпоинты задачи в хронологическом порядке (для resume, I6)."""
        conn = connect(self.db_path)
        cursor = conn.cursor()
        cursor.execute(
            f"SELECT {_COLUMNS} FROM session_checkpoints WHERE task_id = ? ORDER BY id ASC",
            (task_id,),
        )
        rows = cursor.fetchall()
        conn.close()
        return [_row_to_dict(row) for row in rows]

    def mark_status(self, checkpoint_id: int, status: str) -> None:
        """Меняет статус чекпоинта (in_progress, limit_hit, error, completed, abandoned)."""
        _validate_status(status)
        conn = connect(self.db_path)
        conn.execute(
            "UPDATE session_checkpoints SET status = ? WHERE id = ?",
            (status, checkpoint_id),
        )
        conn.commit()
        conn.close()


_checkpoint_manager: CheckpointManager | None = None


def get_checkpoint_manager(db_path: str = "memory/agent_memory.db") -> CheckpointManager:
    """Возвращает глобальный экземпляр менеджера чекпоинтов."""
    global _checkpoint_manager
    if _checkpoint_manager is None:
        _checkpoint_manager = CheckpointManager(db_path)
    return _checkpoint_manager
