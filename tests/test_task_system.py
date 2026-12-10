"""Тесты трекера задач: tasks, task_attempts, task_insights."""

import sqlite3


def _tables(db_path: str) -> set[str]:
    conn = sqlite3.connect(db_path)
    rows = conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
    conn.close()
    return {row[0] for row in rows}


def test_task_tracker_creates_tables(db_path):
    from memory.task_tracker import TaskTracker

    TaskTracker(db_path=db_path)
    tables = _tables(db_path)
    assert {"tasks", "task_attempts", "task_insights"} <= tables


def test_create_and_get_task_roundtrip(db_path):
    from memory.task_tracker import TaskTracker

    tracker = TaskTracker(db_path=db_path)
    task_id = tracker.create_task("session-1", "Проанализировать выдачу Google")
    task = tracker.get_task(task_id)

    assert task is not None
    assert task["description"] == "Проанализировать выдачу Google"
    assert task["status"] == "in_progress"


def test_incomplete_tasks_visible_across_sessions(db_path):
    """Кросс-сессионная видимость незавершённых задач (T005, I5–I6).

    Задача сессии `old-session` видна глобальному списку незавершённых —
    после «рестарта» новая сессия находит незавершённую работу (регрессия к инциденту).
    Сессионный фильтр сохраняется при явном session_id.
    """
    from memory.task_tracker import TaskTracker

    tracker = TaskTracker(db_path=db_path)
    tracker.create_task("old-session", "Анализ ubsoft.ru")

    assert [t["description"] for t in tracker.get_incomplete_tasks()] == ["Анализ ubsoft.ru"]
    assert len(tracker.get_incomplete_tasks("old-session")) == 1
    assert tracker.get_incomplete_tasks("new-session") == []


def test_task_results_manager_creates_table(db_path):
    from memory.task_results import TaskResultsManager

    TaskResultsManager(db_path=db_path)
    assert "task_results" in _tables(db_path)


def test_save_and_get_result_roundtrip(db_path):
    from memory.task_results import TaskResultsManager

    manager = TaskResultsManager(db_path=db_path)
    result_id = manager.save_result(
        session_id="session-1",
        result_type="search_results",
        content={"urls": ["https://example.com"]},
        title="Выдача Google",
    )
    result = manager.get_result(result_id)

    assert result is not None
    assert result["title"] == "Выдача Google"
    assert "example.com" in str(result["content"])
