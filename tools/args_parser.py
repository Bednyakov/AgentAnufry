"""
Безопасный парсинг аргументов tool-call (T009).

Модель может обрезать JSON аргументов по max_tokens («Unterminated string…»).
Голый json.loads в этом случае роняет agent_loop. Здесь — нормализация аргументов
и структурированная ToolArgsError с подсказкой модели (chunked write / append).
"""

from __future__ import annotations

import json
from typing import Any

_PREVIEW_LIMIT = 200

_HINT_TRUNCATED = (
    "JSON аргументов обрезан (вероятно, упёрлись в max_tokens). "
    "Не помещай большой payload в один вызов: запиши первую часть через write_file, "
    "остальное — append: true кусками; многоэтапные отчёты разбивай на отдельные файлы "
    "(например, stage_N_*.md) или result/save по этапам."
)

_HINT_INVALID = (
    "JSON аргументов повреждён. Вызови инструмент заново: корректный JSON-объект "
    'вида {"path": "...", "content": "..."}.'
)

_HINT_NOT_OBJECT = (
    'Аргументы инструмента должны быть JSON-объектом (например, {"path": "...", "content": "..."}).'
)


class ToolArgsError(Exception):
    """Некорректные/обрезанные аргументы tool-call."""

    def __init__(
        self,
        message: str,
        *,
        reason: str,
        char_pos: int | None = None,
        raw_preview: str = "",
        hint: str = "",
    ):
        super().__init__(message)
        self.reason = reason  # truncated | invalid | not_object
        self.char_pos = char_pos
        self.raw_preview = raw_preview
        self.hint = hint

    def as_tool_result(self) -> dict[str, Any]:
        """Структурированный tool-result для модели (Graceful degradation, T006-стиль)."""
        return {
            "error": str(self),
            "hint": self.hint,
            "reason": self.reason,
            "char_pos": self.char_pos,
            "raw_preview": self.raw_preview,
        }


def _preview(raw: str) -> str:
    if len(raw) <= _PREVIEW_LIMIT:
        return raw
    return raw[:_PREVIEW_LIMIT] + "…"


def _classify_decode_error(exc: json.JSONDecodeError, raw: str) -> str:
    """truncated — обрыв строки/объекта (max_tokens); invalid — прочий мусор."""
    msg = (exc.msg or "").lower()
    if "unterminated" in msg:
        return "truncated"
    # «Expecting ',' delimiter» / «Expecting ':'» у самого конца — типичный обрыв
    tail = raw[max(0, (exc.pos or 0) - 1) :].rstrip()
    if exc.pos is not None and exc.pos >= len(raw.rstrip()) - 1:
        return "truncated"
    if "expecting" in msg and not tail:
        return "truncated"
    return "invalid"


def parse_tool_arguments(raw: Any) -> dict[str, Any]:
    """
    Нормализует аргументы tool-call в dict.

    - None / пустая строка / "{}" → {}
    - dict → копия
    - валидный JSON-объект → dict
    - иначе → ToolArgsError (reason: truncated | invalid | not_object)
    """
    if raw is None:
        return {}
    if isinstance(raw, dict):
        return dict(raw)
    if not isinstance(raw, str):
        raise ToolArgsError(
            f"Аргументы инструмента имеют неподдерживаемый тип: {type(raw).__name__}",
            reason="invalid",
            raw_preview=_preview(str(raw)),
            hint=_HINT_INVALID,
        )

    text = raw.strip()
    if not text:
        return {}

    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        reason = _classify_decode_error(exc, text)
        hint = _HINT_TRUNCATED if reason == "truncated" else _HINT_INVALID
        raise ToolArgsError(
            f"Некорректный JSON аргументов: {exc.msg} (line {exc.lineno}, col {exc.colno})",
            reason=reason,
            char_pos=exc.pos,
            raw_preview=_preview(text),
            hint=hint,
        ) from exc

    if not isinstance(data, dict):
        raise ToolArgsError(
            f"Аргументы инструмента должны быть JSON-объектом, получен: {type(data).__name__}",
            reason="not_object",
            raw_preview=_preview(text),
            hint=_HINT_NOT_OBJECT,
        )
    return data
