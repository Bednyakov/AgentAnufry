"""Тесты чекпоинтов состояния цикла агента (memory/checkpoints.py, инварианты I1–I2)."""

import json
import sqlite3
from types import SimpleNamespace

import pytest

MESSAGES = [
    {"role": "system", "content": "ты агент"},
    {"role": "user", "content": "проанализируй выдачу"},
    {
        "role": "assistant",
        "content": "",
        "tool_calls": [
            {
                "id": "call-1",
                "type": "function",
                "function": {"name": "run_shell", "arguments": json.dumps({"command": "ls"})},
            }
        ],
    },
    {"role": "tool", "tool_call_id": "call-1", "content": json.dumps({"ok": True})},
]


def test_save_and_load_checkpoint_roundtrip(db_path):
    from memory.checkpoints import CheckpointManager

    manager = CheckpointManager(db_path=db_path)
    checkpoint_id = manager.save_checkpoint("sess-1", MESSAGES, iteration=1)

    loaded = manager.load_latest_checkpoint("sess-1")

    assert loaded is not None
    assert loaded["id"] == checkpoint_id
    assert loaded["session_id"] == "sess-1"
    assert loaded["task_id"] is None
    assert loaded["status"] == "in_progress"
    assert loaded["iteration"] == 1
    assert len(loaded["messages"]) == len(MESSAGES)
    for expected, actual in zip(MESSAGES, loaded["messages"], strict=True):
        assert actual == expected


def test_load_latest_checkpoint_none_for_unknown_session(db_path):
    from memory.checkpoints import CheckpointManager

    manager = CheckpointManager(db_path=db_path)
    assert manager.load_latest_checkpoint("unknown-session") is None


def test_list_checkpoints_ordered(db_path):
    from memory.checkpoints import CheckpointManager

    manager = CheckpointManager(db_path=db_path)
    first_id = manager.save_checkpoint(
        "sess-1", [{"role": "user", "content": "шаг 1"}], iteration=1, status="in_progress"
    )
    second_id = manager.save_checkpoint(
        "sess-1", [{"role": "user", "content": "шаг 2"}], iteration=2, status="limit_hit"
    )
    manager.save_checkpoint("other-session", [{"role": "user", "content": "чужая сессия"}])

    checkpoints = manager.list_checkpoints("sess-1")

    assert [c["id"] for c in checkpoints] == [first_id, second_id]
    assert [c["status"] for c in checkpoints] == ["in_progress", "limit_hit"]


def test_mark_status(db_path):
    from memory.checkpoints import CheckpointManager

    manager = CheckpointManager(db_path=db_path)
    checkpoint_id = manager.save_checkpoint("sess-1", MESSAGES, iteration=3, status="in_progress")

    manager.mark_status(checkpoint_id, "limit_hit")

    assert manager.load_checkpoint(checkpoint_id)["status"] == "limit_hit"


def test_checkpoint_survives_new_manager_instance(db_path):
    """Данные в БД, не в RAM: чекпоинт читается после «рестарта» (новая инстанция)."""
    from memory.checkpoints import CheckpointManager

    CheckpointManager(db_path=db_path).save_checkpoint("sess-1", MESSAGES)

    loaded = CheckpointManager(db_path=db_path).load_latest_checkpoint("sess-1")

    assert loaded is not None
    assert loaded["messages"] == MESSAGES


def test_save_checkpoint_rejects_unknown_status(db_path):
    from memory.checkpoints import CheckpointManager

    manager = CheckpointManager(db_path=db_path)
    with pytest.raises(ValueError):
        manager.save_checkpoint("sess-1", MESSAGES, status="whatever")


def test_load_rejects_corrupt_messages_json(db_path):
    from memory.checkpoints import CheckpointManager

    manager = CheckpointManager(db_path=db_path)
    checkpoint_id = manager.save_checkpoint("sess-1", MESSAGES)

    conn = sqlite3.connect(db_path)
    conn.execute(
        "UPDATE session_checkpoints SET messages_json = ? WHERE id = ?",
        ("not-a-list", checkpoint_id),
    )
    conn.commit()
    conn.close()

    with pytest.raises(ValueError):
        manager.load_checkpoint(checkpoint_id)


# --- Интеграция с agent_loop: LLM и execute_tool мокаются, сеть не используется ---


def _completion_with_tool_call():
    tool_call = SimpleNamespace(
        id="call-1",
        function=SimpleNamespace(name="run_shell", arguments=json.dumps({"command": "ls"})),
    )
    message = SimpleNamespace(content="", tool_calls=[tool_call])
    return SimpleNamespace(choices=[SimpleNamespace(message=message)], usage=None)


def _completion_final(text: str = "Готово."):
    message = SimpleNamespace(content=text, tool_calls=None)
    return SimpleNamespace(choices=[SimpleNamespace(message=message)], usage=None)


class _FakeMemory:
    def __init__(self):
        self.conversations: list[dict] = []

    async def add_conversation(self, session_id, role, content, metadata=None):
        self.conversations.append({"session_id": session_id, "role": role, "content": content})
        return None

    async def build_context_prompt(self, query, session_id, **kwargs):
        return ""


class _FakeResults:
    def build_results_context(self, session_id, limit=5):
        return ""


async def _fake_execute_tool(name, arguments, session_id="", task_id=None):
    return {"ok": True, "tool": name}


def _patch_agent_env(monkeypatch, tmp_path, completions):
    """Моки LLM/инструментов/памяти; чекпоинты и задачи пишутся во временную БД."""
    import main
    from memory.checkpoints import CheckpointManager
    from memory.task_lifecycle import TaskLifecycle

    remaining = list(completions)

    async def fake_create_completion(messages, tools=None, tool_choice="auto", **kwargs):
        return remaining.pop(0)

    monkeypatch.setattr(main.llm_provider, "create_completion", fake_create_completion)
    monkeypatch.setattr(main, "execute_tool", _fake_execute_tool)
    monkeypatch.setattr(main, "get_memory_manager", lambda: _FakeMemory())
    monkeypatch.setattr(main, "get_results_manager", lambda: _FakeResults())
    db_file = tmp_path / "checkpoints.db"
    monkeypatch.setattr(
        main, "get_checkpoint_manager", lambda: CheckpointManager(db_path=str(db_file))
    )
    monkeypatch.setattr(main, "get_task_lifecycle", lambda: TaskLifecycle(db_path=str(db_file)))
    return main, str(db_file)


async def test_agent_loop_saves_limit_hit_checkpoint(monkeypatch, tmp_path):
    """После исчерпания итераций в БД есть чекпоинт limit_hit с полным messages."""
    from memory.checkpoints import CheckpointManager

    main, db_file = _patch_agent_env(
        monkeypatch, tmp_path, [_completion_with_tool_call(), _completion_with_tool_call()]
    )
    monkeypatch.setattr(main, "MAX_ITERATIONS", 2)
    fake_memory = _FakeMemory()
    monkeypatch.setattr(main, "get_memory_manager", lambda: fake_memory)

    result = await main.agent_loop("проанализируй выдачу", "sess-limit")

    # Структурированный статус (T007, п.5), а не просто строка
    assert result["status"] == "limit_hit"
    assert result["message"] == "Достигнут лимит итераций. Задача не завершена."
    assert result["checkpoint_id"] is not None
    assert result["task_id"] is not None
    # Текст сообщения не теряется: сохранён в conversations (T007, п.5)
    assert fake_memory.conversations[-1] == {
        "session_id": "sess-limit",
        "role": "assistant",
        "content": "Достигнут лимит итераций. Задача не завершена.",
    }
    manager = CheckpointManager(db_path=db_file)
    # Чекпоинт после каждого раунда tool_calls + финальный limit_hit
    assert [c["status"] for c in manager.list_checkpoints("sess-limit")] == [
        "in_progress",
        "in_progress",
        "limit_hit",
    ]
    loaded = manager.load_latest_checkpoint("sess-limit")
    assert loaded is not None
    assert loaded["status"] == "limit_hit"
    assert loaded["iteration"] == 2
    # Полный ход работы: system + user + 2 раунда (assistant с tool_calls + результат инструмента)
    assert len(loaded["messages"]) == 2 + 2 * 2
    assert len([m for m in loaded["messages"] if m["role"] == "tool"]) == 2
    assert len([m for m in loaded["messages"] if m.get("tool_calls")]) == 2


async def test_agent_loop_saves_completed_checkpoint(monkeypatch, tmp_path):
    from memory.checkpoints import CheckpointManager

    main, db_file = _patch_agent_env(
        monkeypatch, tmp_path, [_completion_with_tool_call(), _completion_final("Готово.")]
    )

    result = await main.agent_loop("проанализируй выдачу", "sess-done")

    assert result == "Готово."
    loaded = CheckpointManager(db_path=db_file).load_latest_checkpoint("sess-done")
    assert loaded is not None
    assert loaded["status"] == "completed"
    # Полный ход работы включает финальный ответ ассистента
    assert loaded["messages"][-1] == {"role": "assistant", "content": "Готово."}
    assert len([m for m in loaded["messages"] if m.get("tool_calls")]) == 1


async def test_agent_loop_saves_error_checkpoint_and_reraises(monkeypatch, tmp_path):
    from memory.checkpoints import CheckpointManager

    main, db_file = _patch_agent_env(monkeypatch, tmp_path, [])

    async def boom(messages, tools=None, tool_choice="auto", **kwargs):
        raise RuntimeError("LLM упал")

    monkeypatch.setattr(main.llm_provider, "create_completion", boom)

    with pytest.raises(RuntimeError, match="LLM упал"):
        await main.agent_loop("проанализируй выдачу", "sess-err")

    loaded = CheckpointManager(db_path=db_file).load_latest_checkpoint("sess-err")
    assert loaded is not None
    assert loaded["status"] == "error"
    assert loaded["messages"][1] == {"role": "user", "content": "проанализируй выдачу"}
