"""T009: безопасный парсинг аргументов tool-call (обрыв JSON по max_tokens)."""

import json
from types import SimpleNamespace

import pytest


def test_parse_valid_object():
    from tools.args_parser import parse_tool_arguments

    raw = '{"path": "a.md", "content": "x"}'
    assert parse_tool_arguments(raw) == {"path": "a.md", "content": "x"}


def test_parse_empty_and_none():
    from tools.args_parser import parse_tool_arguments

    assert parse_tool_arguments("") == {}
    assert parse_tool_arguments(None) == {}
    assert parse_tool_arguments("{}") == {}
    assert parse_tool_arguments("   ") == {}


def test_parse_dict_passthrough():
    from tools.args_parser import parse_tool_arguments

    src = {"path": "a.md", "content": "x"}
    result = parse_tool_arguments(src)
    assert result == src
    assert result is not src


def test_parse_non_object_json_raises():
    from tools.args_parser import ToolArgsError, parse_tool_arguments

    for raw in ("[]", "123", '"строка"', "null"):
        with pytest.raises(ToolArgsError) as exc_info:
            parse_tool_arguments(raw)
        assert exc_info.value.reason == "not_object"


def test_parse_truncated_string_raises_truncated():
    """Префикс из инцидента: content обрезан на char 53 — reason=truncated + hint про append."""
    from tools.args_parser import ToolArgsError, parse_tool_arguments

    # Ровно тот случай: '{"path": "stage_1_indexation_report.md", "content": "' (53 символа до кавычки значения)
    raw = '{"path": "stage_1_indexation_report.md", "content": "'

    with pytest.raises(ToolArgsError) as exc_info:
        parse_tool_arguments(raw)

    err = exc_info.value
    assert err.reason == "truncated"
    assert err.char_pos is not None

    tool_result = err.as_tool_result()
    assert "error" in tool_result
    assert tool_result["reason"] == "truncated"
    hint = tool_result["hint"].lower()
    assert "append" in hint or "частям" in hint or "куск" in hint
    assert "raw_preview" in tool_result


def test_parse_invalid_raises_invalid():
    from tools.args_parser import ToolArgsError, parse_tool_arguments

    with pytest.raises(ToolArgsError) as exc_info:
        parse_tool_arguments("{not json")
    assert exc_info.value.reason == "invalid"


def test_parse_truncated_inner_object_raises_truncated():
    from tools.args_parser import ToolArgsError, parse_tool_arguments

    raw = '{"path": "raw/pages_meta.json", "offset": 145'
    with pytest.raises(ToolArgsError) as exc_info:
        parse_tool_arguments(raw)
    assert exc_info.value.reason == "truncated"


async def test_agent_loop_survives_truncated_tool_args(monkeypatch, tmp_path):
    """Обрезанные tool-args не роняют цикл: tool-result с error, затем финальный ответ."""
    from tests.test_checkpoints import _completion_final, _patch_agent_env

    main, db_file = _patch_agent_env(monkeypatch, tmp_path, [])

    truncated_args = '{"path": "stage_1_indexation_report.md", "content": "---\\n## Отчёт'
    tool_call = SimpleNamespace(
        id="call-bad",
        function=SimpleNamespace(name="write_file", arguments=truncated_args),
    )
    bad_completion = SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content="", tool_calls=[tool_call]))],
        usage=None,
    )

    completions = [bad_completion, _completion_final("Готово, отчёт сохранён порциями.")]

    async def fake_create_completion(messages, tools=None, tool_choice="auto", **kwargs):
        return completions.pop(0)

    monkeypatch.setattr(main.llm_provider, "create_completion", fake_create_completion)

    result = await main.agent_loop("сделай SEO-отчёт", "sess-trunc")

    assert result == "Готово, отчёт сохранён порциями."

    # execute_tool не должен был вызываться с мусорными args
    # (в _fake_execute_tool всегда {"ok": True}; проверяем messages через чекпоинт)
    from memory.checkpoints import CheckpointManager

    loaded = CheckpointManager(db_path=db_file).load_latest_checkpoint("sess-trunc")
    assert loaded is not None
    assert loaded["status"] == "completed"

    tool_messages = [m for m in loaded["messages"] if m.get("role") == "tool"]
    assert tool_messages, "ожидалось tool-сообщение с ошибкой парсинга"
    payload = json.loads(tool_messages[0]["content"])
    assert payload.get("reason") == "truncated"
    assert "error" in payload

    # Каталог/промпт: подсказка про chunked-запись присутствует в as_tool_result
    assert "hint" in payload
