"""
Resume задачи с места остановки — операция первого класса (инвариант I6).

Агрегирует состояние задачи из репозиториев T001–T003: задача и попытки (TaskTracker),
чекпоинты сообщений (CheckpointManager), сохранённые результаты (TaskResultsManager).
"""

from pathlib import Path
from typing import Any

from memory.checkpoints import CheckpointManager
from memory.task_results import TaskResultsManager
from memory.task_tracker import TaskTracker

DEFAULT_DB_PATH = "memory/agent_memory.db"

# Статусы чекпоинтов, с которых продолжается работа цикла.
RESUMABLE_CHECKPOINT_STATUSES = ("limit_hit", "error", "in_progress")

# Сколько последних чекпоинтов показывать в контексте.
RECENT_CHECKPOINTS_LIMIT = 5


def build_resume_context(task_id: int, db_path: str | Path = DEFAULT_DB_PATH) -> dict[str, Any]:
    """Собирает контекст незавершённой задачи и готовый messages-список для продолжения цикла.

    Raises:
        ValueError: задача с таким task_id не найдена.
    """
    tracker = TaskTracker(db_path=str(db_path))
    task = tracker.get_task(task_id)
    if task is None:
        raise ValueError(f"Задача #{task_id} не найдена")

    checkpoints = CheckpointManager(db_path=str(db_path)).list_checkpoints_for_task(task_id)
    resumable = [c for c in checkpoints if c["status"] in RESUMABLE_CHECKPOINT_STATUSES]
    latest = resumable[-1] if resumable else None

    return {
        "task": task,
        "attempts": tracker.get_task_attempts(task_id),
        "insights": tracker.get_task_insights(task_id),
        "results": TaskResultsManager(db_path=str(db_path)).get_task_results(task_id),
        "checkpoints": [
            {key: c[key] for key in ("id", "session_id", "status", "iteration", "created_at")}
            for c in checkpoints[-RECENT_CHECKPOINTS_LIMIT:]
        ],
        "checkpoint": (
            {key: latest[key] for key in ("id", "session_id", "status", "iteration", "created_at")}
            if latest
            else None
        ),
        "messages": list(latest["messages"]) if latest else [],
    }


def list_unfinished_tasks(db_path: str | Path = DEFAULT_DB_PATH) -> list[dict[str, Any]]:
    """Незавершённые задачи по всем сессиям — для resume-меню при старте (I5–I6)."""
    return TaskTracker(db_path=str(db_path)).get_incomplete_tasks(None)
