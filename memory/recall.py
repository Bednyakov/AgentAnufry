"""
Кросс-сессионный recall: единый поиск по всем источникам памяти (инвариант I5).

Паттерн Repository поверх таблиц T001 (facts, conversations, tasks, task_results).
Graceful degradation: недоступные эмбеддинги → keyword-поиск, а не пустой результат.
"""

import json
import logging
import re
from pathlib import Path
from typing import Any

from memory.schema import connect, init_db

log = logging.getLogger(__name__)

DEFAULT_DB_PATH = "memory/agent_memory.db"


def _normalize_query(query: str) -> list[str]:
    """Нормализация запроса: lower + разбиение на слова (стемминг не требуется)."""
    return [word for word in re.split(r"[^\w]+", query.lower(), flags=re.UNICODE) if word]


def _keyword_score(text: str, words: list[str]) -> float:
    """Доля слов запроса, найденных в тексте (FTS-подобный подсчёт совпадений)."""
    if not words:
        return 0.0
    lowered = text.lower()
    matched = sum(1 for word in words if word in lowered)
    return matched / len(words)


def _cosine_similarity(vec1: list[float], vec2: list[float]) -> float:
    dot = sum(a * b for a, b in zip(vec1, vec2))
    norm1 = sum(a * a for a in vec1) ** 0.5
    norm2 = sum(b * b for b in vec2) ** 0.5
    if not norm1 or not norm2:
        return 0.0
    return dot / (norm1 * norm2)


def _item(source: str, row_id: int, content: str, score: float, created_at: Any) -> dict[str, Any]:
    return {
        "source": source,
        "id": row_id,
        "content": content,
        "score": float(score),
        "created_at": created_at,
    }


# Keyword-источники: фиксированные запросы к таблицам T001 (id, текст, created_at).
_KEYWORD_SOURCES: list[tuple[str, str, str]] = [
    (
        "conversations",
        "SELECT id, content, created_at FROM conversations",
        "SELECT id, content, created_at FROM conversations WHERE session_id = ?",
    ),
    (
        "tasks",
        "SELECT id, description, created_at FROM tasks",
        "SELECT id, description, created_at FROM tasks WHERE session_id = ?",
    ),
]


class RecallEngine:
    """Поиск по фактам, диалогам, задачам и результатам — по всем сессиям (I5)."""

    def __init__(self, db_path: str | Path = DEFAULT_DB_PATH, memory_manager: Any | None = None):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._memory_manager = memory_manager
        init_db(self.db_path)

    async def _get_embedding(self, text: str) -> list[float] | None:
        """Эмбеддинг запроса; None — эмбеддинги недоступны, работает keyword-режим."""
        if self._memory_manager is None:
            return None
        try:
            embedding = await self._memory_manager._get_embedding(text)
        except Exception:
            log.warning("Эмбеддинг запроса недоступен, переходим на keyword-поиск", exc_info=True)
            return None
        return embedding or None

    def _embedding_model(self) -> str | None:
        if self._memory_manager is None:
            return None
        return getattr(self._memory_manager, "embeddings_model", None)

    async def recall(
        self, query: str, *, session_id: str | None = None, limit: int = 10
    ) -> list[dict[str, Any]]:
        """Единый поиск по всем источникам. session_id=None — по всем сессиям (I5)."""
        if not query or not query.strip():
            return []
        words = _normalize_query(query)
        query_embedding = await self._get_embedding(query)

        results: list[dict[str, Any]] = []
        results.extend(self._search_facts(words, query_embedding))
        for source, sql_all, sql_session in _KEYWORD_SOURCES:
            results.extend(
                self._search_keyword_source(source, sql_all, sql_session, words, session_id)
            )
        results.extend(self._search_task_results(words, session_id))

        results.sort(key=lambda item: item["score"], reverse=True)
        return results[:limit]

    def _search_facts(
        self, words: list[str], query_embedding: list[float] | None
    ) -> list[dict[str, Any]]:
        conn = connect(self.db_path)
        try:
            rows = conn.execute(
                "SELECT id, content, embedding, embedding_model, embedding_dim, created_at FROM facts"
            ).fetchall()
        finally:
            conn.close()

        results = []
        for fact_id, content, embedding_blob, embedding_model, embedding_dim, created_at in rows:
            score = 0.0
            if query_embedding and embedding_blob and embedding_model == self._embedding_model():
                try:
                    stored = json.loads(embedding_blob)
                except (TypeError, ValueError):
                    stored = None
                if stored and (not embedding_dim or len(stored) == embedding_dim):
                    score = max(0.0, _cosine_similarity(query_embedding, stored))
            if score == 0.0:
                score = _keyword_score(content, words)
            if score > 0.0:
                results.append(_item("facts", fact_id, content, score, created_at))
        return results

    def _search_keyword_source(
        self,
        source: str,
        sql_all: str,
        sql_session: str,
        words: list[str],
        session_id: str | None,
    ) -> list[dict[str, Any]]:
        """Keyword-поиск по таблице (id, текст, created_at) с опциональным фильтром сессии."""
        conn = connect(self.db_path)
        try:
            if session_id is None:
                rows = conn.execute(sql_all).fetchall()
            else:
                rows = conn.execute(sql_session, (session_id,)).fetchall()
        finally:
            conn.close()

        results = []
        for row_id, content, created_at in rows:
            score = _keyword_score(content, words)
            if score > 0.0:
                results.append(_item(source, row_id, content, score, created_at))
        return results

    def _search_task_results(
        self, words: list[str], session_id: str | None
    ) -> list[dict[str, Any]]:
        conn = connect(self.db_path)
        try:
            if session_id is None:
                rows = conn.execute(
                    "SELECT id, title, content, created_at FROM task_results"
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT id, title, content, created_at FROM task_results WHERE session_id = ?",
                    (session_id,),
                ).fetchall()
        finally:
            conn.close()

        results = []
        for row_id, title, content, created_at in rows:
            full_text = f"{title}\n{content}" if title else content
            score = _keyword_score(full_text, words)
            if score > 0.0:
                display = f"{title}: {content}" if title else content
                results.append(_item("task_results", row_id, display, score, created_at))
        return results


async def recall(
    query: str,
    *,
    session_id: str | None = None,
    limit: int = 10,
    db_path: str | Path = DEFAULT_DB_PATH,
    memory_manager: Any | None = None,
) -> list[dict[str, Any]]:
    """Единый API поиска по всем источникам памяти (I5).

    session_id — опциональный фильтр; по умолчанию поиск идёт по всем сессиям.
    При недоступных эмбеддингах деградирует до keyword-поиска, а не до пустоты.
    """
    engine = RecallEngine(db_path=db_path, memory_manager=memory_manager)
    return await engine.recall(query, session_id=session_id, limit=limit)
