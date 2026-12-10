"""
Менеджер долговременной памяти агента.
Использует SQLite для хранения и embeddings для семантического поиска.
Поддерживает версионирование эмбеддингов, батчинг, локальные модели и миграцию.
"""

import asyncio
import json
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import numpy as np
from openai import AsyncOpenAI

from config import (
    EMBEDDINGS_API_KEY,
    EMBEDDINGS_BASE_URL,
    EMBEDDINGS_MODEL,
    EMBEDDINGS_PROVIDER,
    IMPORTANCE_CLASSIFIER_ENABLED,
    IMPORTANCE_CLASSIFIER_MAX_RETRIES,
    IMPORTANCE_CLASSIFIER_MODEL,
    LLM_API_KEY,
    LLM_BASE_URL,
    LOCAL_EMBEDDINGS_MODEL,
)
from llm.budget import get_request_budget
from llm.errors import LLMBudgetExceeded
from memory.recall import recall as recall_search
from memory.schema import connect, init_db


class MemoryManager:
    """
    Управляет долговременной памятью агента:
    - Хранит важные факты, диалоги, информацию о навыках
    - Использует embeddings для семантического поиска
    - Автоматически классифицирует важность информации
    - Очищает устаревшие данные
    - Поддерживает версионирование эмбеддингов и миграцию между моделями
    """

    def __init__(self, db_path: str = "memory/agent_memory.db"):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)

        # Клиент для embeddings (API)
        self.embeddings_client = AsyncOpenAI(
            api_key=EMBEDDINGS_API_KEY, base_url=EMBEDDINGS_BASE_URL
        )
        self.embeddings_model = EMBEDDINGS_MODEL
        self.embeddings_provider = EMBEDDINGS_PROVIDER

        # Клиент для локальных embeddings (sentence-transformers)
        self._local_embeddings_model = None
        self._local_model_name = LOCAL_EMBEDDINGS_MODEL

        # Клиент для классификации важности
        self.llm_client = AsyncOpenAI(api_key=LLM_API_KEY, base_url=LLM_BASE_URL)
        self.classifier_model = IMPORTANCE_CLASSIFIER_MODEL
        # LLM-классификация важности отключается флагом (I7): fallback — эвристика
        self.classifier_enabled = IMPORTANCE_CLASSIFIER_ENABLED
        self.classifier_max_retries = IMPORTANCE_CLASSIFIER_MAX_RETRIES

        init_db(self.db_path)

    def _get_local_embeddings_model(self):
        """Ленивая инициализация локальной модели эмбеддингов."""
        if self._local_embeddings_model is None:
            try:
                from sentence_transformers import SentenceTransformer

                print(f"🔄 Загрузка локальной модели эмбеддингов: {self._local_model_name}")
                self._local_embeddings_model = SentenceTransformer(self._local_model_name)
                print("✅ Локальная модель загружена успешно")
            except ImportError:
                print(
                    "⚠️ sentence-transformers не установлен. Установите: pip install sentence-transformers"
                )
                self._local_embeddings_model = False  # Маркер что попытка была
            except Exception as e:
                print(f"⚠️ Ошибка загрузки локальной модели: {e}")
                self._local_embeddings_model = False
        return self._local_embeddings_model

    async def _get_embedding(self, text: str) -> list[float]:
        """Получает embedding для текста через API или локальную модель."""
        # Локальные embeddings
        if self.embeddings_provider == "local":
            return await self._get_local_embedding(text)

        # API embeddings
        try:
            # Для Yandex Cloud и других провайдеров, которые не поддерживают embeddings,
            # отключаем их использование
            if (
                self.embeddings_provider == "openai"
                and "yandex" in self.embeddings_client.base_url.lower()
            ):
                # Yandex Cloud не поддерживает embeddings API
                return []

            response = await self.embeddings_client.embeddings.create(
                model=self.embeddings_model, input=text, encoding_format="float"
            )
            return response.data[0].embedding
        except Exception as e:
            print(
                f"⚠️ Ошибка получения embedding (модель: {self.embeddings_model}, провайдер: {self.embeddings_provider}): {e}"
            )
            return []

    async def _get_local_embedding(self, text: str) -> list[float]:
        """Получает embedding через локальную модель sentence-transformers."""
        model = self._get_local_embeddings_model()
        if not model:
            return []

        try:
            # sentence-transformers работает синхронно, запускаем в executor
            loop = asyncio.get_event_loop()
            embedding = await loop.run_in_executor(None, model.encode, text)
            return embedding.tolist()
        except Exception as e:
            print(f"⚠️ Ошибка локального embedding: {e}")
            return []

    async def _get_embeddings_batch(
        self, texts: list[str], batch_size: int = 50
    ) -> list[list[float]]:
        """
        Получает embeddings для списка текстов батчами.
        Поддерживает и API, и локальные модели.
        """
        if not texts:
            return []

        # Локальные embeddings - обрабатываем батчами для эффективности
        if self.embeddings_provider == "local":
            return await self._get_local_embeddings_batch(texts, batch_size)

        # API embeddings - проверяем поддержку батчинга
        all_embeddings = []
        for i in range(0, len(texts), batch_size):
            batch = texts[i : i + batch_size]
            try:
                # Для Yandex Cloud - отключаем
                if (
                    self.embeddings_provider == "openai"
                    and "yandex" in self.embeddings_client.base_url.lower()
                ):
                    return [[] for _ in texts]

                response = await self.embeddings_client.embeddings.create(
                    model=self.embeddings_model, input=batch, encoding_format="float"
                )
                # Сохраняем порядок
                batch_embeddings = [
                    d.embedding for d in sorted(response.data, key=lambda x: x.index)
                ]
                all_embeddings.extend(batch_embeddings)
            except Exception as e:
                print(f"⚠️ Ошибка батчинга embeddings (батч {i // batch_size + 1}): {e}")
                # Заполняем пустыми для сохранения порядка
                all_embeddings.extend([[] for _ in batch])

        return all_embeddings

    async def _get_local_embeddings_batch(
        self, texts: list[str], batch_size: int = 32
    ) -> list[list[float]]:
        """Получает локальные embeddings батчами."""
        model = self._get_local_embeddings_model()
        if not model:
            return [[] for _ in texts]

        try:
            loop = asyncio.get_event_loop()
            # sentence-transformers поддерживает батчинг нативно
            embeddings = await loop.run_in_executor(
                None, lambda: model.encode(texts, batch_size=batch_size, show_progress_bar=False)
            )
            return embeddings.tolist()
        except Exception as e:
            print(f"⚠️ Ошибка батчинга локальных embeddings: {e}")
            return [[] for _ in texts]

    def _cosine_similarity(self, vec1: list[float], vec2: list[float]) -> float:
        """Вычисляет косинусное сходство между двумя векторами."""
        if not vec1 or not vec2:
            return 0.0
        v1 = np.array(vec1)
        v2 = np.array(vec2)
        return float(np.dot(v1, v2) / (np.linalg.norm(v1) * np.linalg.norm(v2)))

    @staticmethod
    def _heuristic_importance(content: str, context: str = "") -> int:
        """Эвристика без LLM (длина текста, роль) — graceful degradation при отключённом классификаторе."""
        importance = 5
        if len(content) > 200:
            importance += 2
        if "роль: user" in context.lower():
            importance += 1
        return max(1, min(10, importance))

    async def classify_importance(self, content: str, context: str = "") -> int:
        """
        Оценивает важность информации (1-10) для долговременной памяти AI-агента.
        1-3: Малозначимая (удалить через неделю)
        4-6: Средняя (хранить месяц)
        7-10: Важная (хранить долго)

        LLM-классификация ограничена по ретраям и бюджету запросов (I7);
        при отключённом классификаторе/ошибках — эвристика без LLM.
        """
        if not self.classifier_enabled:
            return self._heuristic_importance(content, context)

        prompt = f"""Оцени важность следующей информации для долговременной памяти AI-агента по шкале 1-10.

Информация: {content}
Контекст: {context}

Критерии оценки:
- 1-3: Временная/служебная информация — приветствия, благодарности, подтверждения ("ок", "понял"), мелкие уточнения, повседневная рутина.
- 4-6: Полезная операционная информация — настройки, предпочтения пользователя, рабочие процессы, промежуточные результаты, инструкции.
- 7-10: Критически важная информация — факты о пользователе (имя, роль, цели), УСПЕШНЫЕ РЕШЕНИЯ ПРОБЛЕМ, ошибки и способы их исправления, важные навыки и паттерны, ключевые решения архитектуры.

ВАЖНО: Ошибки, сбои, критические проблемы И ИХ РЕШЕНИЯ — это всегда 7-10, так как они помогают избежать повторения проблем в будущем.

Ответь ТОЛЬКО числом от 1 до 10."""

        # Ретраи ограничены (I7): скрытые вызовы не сжигают квоту незаметно
        max_attempts = 1 + max(0, int(self.classifier_max_retries))
        for attempt in range(1, max_attempts + 1):
            try:
                # Каждый LLM-вызов учитывается в бюджете запросов (I7)
                get_request_budget().charge()
                response = await self.llm_client.chat.completions.create(
                    model=self.classifier_model,
                    messages=[{"role": "user", "content": prompt}],
                    temperature=0.1,
                    max_tokens=400,  # Increased for reasoning models (Nemotron, DeepSeek-R1, etc.)
                )
            except LLMBudgetExceeded:
                # Бюджет исчерпан — не роняем сохранение, откатываемся на эвристику
                return self._heuristic_importance(content, context)
            except Exception as e:
                if attempt < max_attempts:
                    continue  # Retry on exception
                print(f"⚠️ Ошибка классификации важности: {e}")
                return self._heuristic_importance(content, context)

            # Проверяем, что content не None
            response_content = response.choices[0].message.content
            if response_content is None:
                # Empty content - likely hit reasoning token limit
                if attempt < max_attempts:
                    continue  # Retry
                print("⚠️ LLM вернул пустой ответ при классификации важности (после ретраев)")
                return self._heuristic_importance(content, context)

            importance_str = response_content.strip()
            if not importance_str or not any(c.isdigit() for c in importance_str):
                if attempt < max_attempts:
                    continue  # Retry
                return self._heuristic_importance(content, context)

            importance = int("".join(filter(str.isdigit, importance_str)))
            return max(1, min(10, importance))

        return self._heuristic_importance(content, context)

    async def add_fact(
        self,
        content: str,
        category: str = "general",
        importance: int | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> int:
        """Добавляет факт в долговременную память с версионированием эмбеддинга."""
        if importance is None:
            importance = await self.classify_importance(content, category)

        embedding = await self._get_embedding(content)
        embedding_blob = json.dumps(embedding) if embedding else None
        embedding_model = self.embeddings_model if embedding else None
        embedding_dim = len(embedding) if embedding else None

        conn = connect(self.db_path)
        cursor = conn.cursor()

        cursor.execute(
            """
            INSERT INTO facts (content, category, importance, embedding, embedding_model, embedding_dim, metadata)
            VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
            (
                content,
                category,
                importance,
                embedding_blob,
                embedding_model,
                embedding_dim,
                json.dumps(metadata) if metadata else None,
            ),
        )

        fact_id = cursor.lastrowid
        conn.commit()
        conn.close()

        return fact_id

    async def search_facts(
        self,
        query: str,
        limit: int = 5,
        min_importance: int = 4,
        category: str | None = None,
        require_same_model: bool = True,
    ) -> list[dict[str, Any]]:
        """
        Ищет релевантные факты используя семантический поиск.
        Возвращает топ-N наиболее похожих фактов.

        Args:
            query: Поисковый запрос
            limit: Максимальное количество результатов
            min_importance: Минимальная важность факта
            category: Фильтр по категории
            require_same_model: Если True, ищет только факты с той же моделью эмбеддингов
        """
        query_embedding = await self._get_embedding(query)
        if not query_embedding:
            return []

        conn = connect(self.db_path)
        cursor = conn.cursor()

        # Получаем все факты с достаточной важностью
        sql = "SELECT id, content, category, importance, embedding, embedding_model, embedding_dim, metadata FROM facts WHERE importance >= ?"
        params = [min_importance]

        if category:
            sql += " AND category = ?"
            params.append(category)

        # Фильтруем по модели эмбеддинга, чтобы избежать сравнения несовместимых векторов
        if require_same_model:
            sql += " AND embedding_model = ?"
            params.append(self.embeddings_model)

        cursor.execute(sql, params)
        rows = cursor.fetchall()

        # Вычисляем сходство для каждого факта
        results = []
        for row in rows:
            (
                fact_id,
                content,
                cat,
                importance,
                embedding_blob,
                stored_model,
                stored_dim,
                metadata,
            ) = row
            if not embedding_blob:
                continue

            fact_embedding = json.loads(embedding_blob)

            # Дополнительная проверка размерности
            if stored_dim and len(fact_embedding) != stored_dim:
                print(
                    f"⚠️ Факт #{fact_id}: размерность эмбеддинга не совпадает ({len(fact_embedding)} vs {stored_dim})"
                )
                continue

            similarity = self._cosine_similarity(query_embedding, fact_embedding)

            results.append(
                {
                    "id": fact_id,
                    "content": content,
                    "category": cat,
                    "importance": importance,
                    "similarity": similarity,
                    "metadata": json.loads(metadata) if metadata else {},
                }
            )

        # Обновляем статистику доступа для найденных фактов
        for result in sorted(results, key=lambda x: x["similarity"], reverse=True)[:limit]:
            cursor.execute(
                """
                UPDATE facts 
                SET last_accessed = CURRENT_TIMESTAMP, access_count = access_count + 1
                WHERE id = ?
            """,
                (result["id"],),
            )

        conn.commit()
        conn.close()

        # Сортируем по сходству и возвращаем топ-N
        return sorted(results, key=lambda x: x["similarity"], reverse=True)[:limit]

    async def add_conversation(
        self,
        session_id: str,
        role: str,
        content: str,
        metadata: dict[str, Any] | None = None,
        importance: int | None = None,
    ):
        """Добавляет сообщение в историю диалогов. Явный importance — без LLM (I7)."""
        # Классифицируем важность сообщения
        if importance is None:
            importance = await self.classify_importance(content, f"Роль: {role}")

        conn = connect(self.db_path)
        cursor = conn.cursor()

        cursor.execute(
            """
            INSERT INTO conversations (session_id, role, content, importance, metadata)
            VALUES (?, ?, ?, ?, ?)
        """,
            (session_id, role, content, importance, json.dumps(metadata) if metadata else None),
        )

        conn.commit()
        conn.close()

    def get_recent_conversations(
        self, session_id: str, limit: int = 10, min_importance: int = 3
    ) -> list[dict[str, Any]]:
        """Получает последние N сообщений из текущей сессии."""
        conn = connect(self.db_path)
        cursor = conn.cursor()

        cursor.execute(
            """
            SELECT role, content, importance, created_at, metadata
            FROM conversations
            WHERE session_id = ? AND importance >= ?
            ORDER BY created_at DESC
            LIMIT ?
        """,
            (session_id, min_importance, limit),
        )

        rows = cursor.fetchall()
        conn.close()

        conversations = []
        for role, content, importance, created_at, metadata in rows:
            conversations.append(
                {
                    "role": role,
                    "content": content,
                    "importance": importance,
                    "created_at": created_at,
                    "metadata": json.loads(metadata) if metadata else {},
                }
            )

        return list(reversed(conversations))  # Возвращаем в хронологическом порядке

    async def recall(
        self, query: str, *, session_id: str | None = None, limit: int = 10
    ) -> list[dict[str, Any]]:
        """Кросс-сессионный поиск по всем источникам памяти (I5), см. memory.recall."""
        return await recall_search(
            query,
            session_id=session_id,
            limit=limit,
            db_path=self.db_path,
            memory_manager=self,
        )

    def get_recent_conversations_across_sessions(
        self,
        limit: int = 5,
        min_importance: int = 4,
        exclude_session_id: str | None = None,
    ) -> list[dict[str, Any]]:
        """Последние сообщения из всех сессий — контекст смежных сессий (I5)."""
        conn = connect(self.db_path)
        try:
            sql = (
                "SELECT session_id, role, content, importance, created_at, metadata "
                "FROM conversations WHERE importance >= ?"
            )
            params: list[Any] = [min_importance]
            if exclude_session_id is not None:
                sql += " AND session_id IS NOT ?"
                params.append(exclude_session_id)
            sql += " ORDER BY created_at DESC, id DESC LIMIT ?"
            params.append(limit)
            rows = conn.execute(sql, params).fetchall()
        finally:
            conn.close()

        conversations = []
        for session, role, content, importance, created_at, metadata in rows:
            conversations.append(
                {
                    "session_id": session,
                    "role": role,
                    "content": content,
                    "importance": importance,
                    "created_at": created_at,
                    "metadata": json.loads(metadata) if metadata else {},
                }
            )

        return list(reversed(conversations))  # Возвращаем в хронологическом порядке

    async def add_skill_usage(
        self, skill_name: str, usage_context: str, result: str, success: bool
    ):
        """Сохраняет информацию об использовании навыка с версионированием эмбеддинга."""
        embedding = await self._get_embedding(f"{skill_name}: {usage_context}")
        embedding_blob = json.dumps(embedding) if embedding else None
        embedding_model = self.embeddings_model if embedding else None
        embedding_dim = len(embedding) if embedding else None

        conn = connect(self.db_path)
        cursor = conn.cursor()

        # Проверяем, есть ли уже запись об этом навыке в похожем контексте
        cursor.execute(
            """
            SELECT id, use_count FROM skill_memory
            WHERE skill_name = ? AND usage_context = ?
        """,
            (skill_name, usage_context),
        )

        existing = cursor.fetchone()

        if existing:
            # Обновляем существующую запись
            cursor.execute(
                """
                UPDATE skill_memory
                SET result = ?, success = ?, last_used = CURRENT_TIMESTAMP, use_count = use_count + 1
                WHERE id = ?
            """,
                (result, success, existing[0]),
            )
        else:
            # Создаём новую запись
            cursor.execute(
                """
                INSERT INTO skill_memory (skill_name, usage_context, result, success, embedding, embedding_model, embedding_dim)
                VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
                (
                    skill_name,
                    usage_context,
                    result,
                    success,
                    embedding_blob,
                    embedding_model,
                    embedding_dim,
                ),
            )

        conn.commit()
        conn.close()

    async def get_skill_context(self, skill_name: str, query: str = "") -> list[dict[str, Any]]:
        """Получает контекст предыдущего использования навыка."""
        conn = connect(self.db_path)
        cursor = conn.cursor()

        if query:
            # Семантический поиск по контексту использования
            query_embedding = await self._get_embedding(query)
            if not query_embedding:
                return []

            cursor.execute(
                """
                SELECT usage_context, result, success, embedding, embedding_model, embedding_dim, use_count, last_used
                FROM skill_memory
                WHERE skill_name = ? AND success = 1 AND embedding_model = ?
                ORDER BY last_used DESC
                LIMIT 10
            """,
                (skill_name, self.embeddings_model),
            )

            rows = cursor.fetchall()
            results = []

            for (
                usage_context,
                result,
                success,
                embedding_blob,
                stored_model,
                stored_dim,
                use_count,
                last_used,
            ) in rows:
                if not embedding_blob:
                    continue

                skill_embedding = json.loads(embedding_blob)

                if stored_dim and len(skill_embedding) != stored_dim:
                    continue

                similarity = self._cosine_similarity(query_embedding, skill_embedding)

                results.append(
                    {
                        "usage_context": usage_context,
                        "result": result,
                        "success": bool(success),
                        "use_count": use_count,
                        "last_used": last_used,
                        "similarity": similarity,
                    }
                )

            conn.close()
            return sorted(results, key=lambda x: x["similarity"], reverse=True)[:3]
        else:
            # Просто последние успешные использования
            cursor.execute(
                """
                SELECT usage_context, result, success, use_count, last_used
                FROM skill_memory
                WHERE skill_name = ? AND success = 1
                ORDER BY last_used DESC
                LIMIT 3
            """,
                (skill_name,),
            )

            rows = cursor.fetchall()
            conn.close()

            return [
                {
                    "usage_context": usage_context,
                    "result": result,
                    "success": bool(success),
                    "use_count": use_count,
                    "last_used": last_used,
                }
                for usage_context, result, success, use_count, last_used in rows
            ]

    async def cleanup_old_data(self, days_threshold: int = 30):
        """
        Очищает устаревшие данные:
        - Удаляет малозначимые факты старше N дней
        - Удаляет старые диалоги с низкой важностью
        - Сохраняет важную информацию
        """
        conn = connect(self.db_path)
        cursor = conn.cursor()

        cutoff_date = (datetime.now() - timedelta(days=days_threshold)).isoformat()

        # Удаляем малозначимые факты
        cursor.execute(
            """
            DELETE FROM facts
            WHERE importance <= 3 
            AND created_at < ?
            AND access_count < 2
        """,
            (cutoff_date,),
        )

        deleted_facts = cursor.rowcount

        # Удаляем старые диалоги с низкой важностью
        cursor.execute(
            """
            DELETE FROM conversations
            WHERE importance <= 3
            AND created_at < ?
        """,
            (cutoff_date,),
        )

        deleted_conversations = cursor.rowcount

        conn.commit()
        conn.close()

        return {
            "deleted_facts": deleted_facts,
            "deleted_conversations": deleted_conversations,
            "cutoff_date": cutoff_date,
        }

    async def get_memory_summary(self) -> dict[str, Any]:
        """Возвращает статистику по памяти."""
        conn = connect(self.db_path)
        cursor = conn.cursor()

        cursor.execute("SELECT COUNT(*), AVG(importance) FROM facts")
        facts_count, avg_importance = cursor.fetchone()

        cursor.execute("SELECT COUNT(*) FROM conversations")
        conversations_count = cursor.fetchone()[0]

        cursor.execute("SELECT COUNT(*), SUM(use_count) FROM skill_memory")
        skills_count, total_skill_uses = cursor.fetchone()

        cursor.execute("""
            SELECT category, COUNT(*) 
            FROM facts 
            GROUP BY category 
            ORDER BY COUNT(*) DESC 
            LIMIT 5
        """)
        top_categories = cursor.fetchall()

        # Статистика эмбеддингов
        cursor.execute("SELECT COUNT(*) FROM facts WHERE embedding IS NOT NULL")
        facts_with_embeddings = cursor.fetchone()[0]

        cursor.execute("SELECT COUNT(*) FROM skill_memory WHERE embedding IS NOT NULL")
        skills_with_embeddings = cursor.fetchone()[0]

        cursor.execute(
            "SELECT DISTINCT embedding_model FROM facts WHERE embedding_model IS NOT NULL"
        )
        fact_models = [r[0] for r in cursor.fetchall()]

        cursor.execute(
            "SELECT DISTINCT embedding_model FROM skill_memory WHERE embedding_model IS NOT NULL"
        )
        skill_models = [r[0] for r in cursor.fetchall()]

        conn.close()

        return {
            "facts_count": facts_count or 0,
            "avg_importance": round(avg_importance or 0, 2),
            "conversations_count": conversations_count or 0,
            "skills_tracked": skills_count or 0,
            "total_skill_uses": total_skill_uses or 0,
            "top_categories": [{"category": cat, "count": cnt} for cat, cnt in top_categories],
            "embeddings": {
                "facts_with_embeddings": facts_with_embeddings or 0,
                "skills_with_embeddings": skills_with_embeddings or 0,
                "models_in_facts": fact_models,
                "models_in_skills": skill_models,
                "current_model": self.embeddings_model,
                "current_provider": self.embeddings_provider,
            },
        }

    async def check_embedding_compatibility(self) -> dict[str, Any]:
        """
        Проверяет совместимость текущей модели эмбеддингов с сохраненными векторами.
        Возвращает информацию о сохраненных моделях и нужна ли миграция.
        """
        conn = connect(self.db_path)
        cursor = conn.cursor()

        # Проверяем таблицу facts
        cursor.execute("""
            SELECT embedding_model, embedding_dim, COUNT(*) 
            FROM facts 
            WHERE embedding IS NOT NULL 
            GROUP BY embedding_model, embedding_dim
        """)
        facts_rows = cursor.fetchall()

        # Проверяем таблицу skill_memory
        cursor.execute("""
            SELECT embedding_model, embedding_dim, COUNT(*) 
            FROM skill_memory 
            WHERE embedding IS NOT NULL 
            GROUP BY embedding_model, embedding_dim
        """)
        skills_rows = cursor.fetchall()

        conn.close()

        current_model = self.embeddings_model
        current_dim = None

        # Определяем размерность текущей модели
        if self.embeddings_provider != "local":
            # Для API моделей пробуем получить эмбеддинг тестового текста
            test_embedding = await self._get_embedding("test")
            current_dim = len(test_embedding) if test_embedding else None
        else:
            # Для локальной модели
            model = self._get_local_embeddings_model()
            if model:
                current_dim = model.get_sentence_embedding_dimension()

        stored_models = []
        needs_migration = False

        for model, dim, count in facts_rows:
            stored_models.append({"table": "facts", "model": model, "dim": dim, "count": count})
            if model != current_model or (dim and current_dim and dim != current_dim):
                needs_migration = True

        for model, dim, count in skills_rows:
            stored_models.append(
                {"table": "skill_memory", "model": model, "dim": dim, "count": count}
            )
            if model != current_model or (dim and current_dim and dim != current_dim):
                needs_migration = True

        return {
            "current_model": current_model,
            "current_dim": current_dim,
            "stored_models": stored_models,
            "needs_migration": needs_migration,
            "total_vectors": sum(m["count"] for m in stored_models),
        }

    async def reembed_all_facts(self, batch_size: int = 50) -> dict[str, int]:
        """
        Пересчитывает эмбеддинги для всех фактов текущей моделью.
        Использует батчинг для эффективности.

        Args:
            batch_size: Размер батча для обработки

        Returns:
            Статистика обновления
        """
        conn = connect(self.db_path)
        cursor = conn.cursor()

        cursor.execute("""
            SELECT id, content FROM facts WHERE embedding IS NOT NULL
        """)
        rows = cursor.fetchall()
        conn.close()

        if not rows:
            return {"updated": 0, "failed": 0, "total": 0, "skipped": 0}

        updated = 0
        failed = 0
        skipped = 0

        # Обрабатываем батчами
        for i in range(0, len(rows), batch_size):
            batch = rows[i : i + batch_size]
            texts = [r[1] for r in batch]
            ids = [r[0] for r in batch]

            # Получаем эмбеддинги батчем
            embeddings = await self._get_embeddings_batch(texts, batch_size)

            conn = connect(self.db_path)
            cursor = conn.cursor()

            for fact_id, emb in zip(ids, embeddings):
                if emb:
                    cursor.execute(
                        """
                        UPDATE facts 
                        SET embedding = ?, embedding_model = ?, embedding_dim = ?
                        WHERE id = ?
                    """,
                        (json.dumps(emb), self.embeddings_model, len(emb), fact_id),
                    )
                    updated += 1
                else:
                    failed += 1

            conn.commit()
            conn.close()

            # Небольшая пауза между батчами для API rate limits
            if self.embeddings_provider != "local" and i + batch_size < len(rows):
                await asyncio.sleep(0.1)

        return {"updated": updated, "failed": failed, "skipped": skipped, "total": len(rows)}

    async def reembed_all_skills(self, batch_size: int = 50) -> dict[str, int]:
        """
        Пересчитывает эмбеддинги для всех записей skill_memory текущей моделью.

        Args:
            batch_size: Размер батча для обработки

        Returns:
            Статистика обновления
        """
        conn = connect(self.db_path)
        cursor = conn.cursor()

        cursor.execute("""
            SELECT id, skill_name, usage_context FROM skill_memory WHERE embedding IS NOT NULL
        """)
        rows = cursor.fetchall()
        conn.close()

        if not rows:
            return {"updated": 0, "failed": 0, "total": 0, "skipped": 0}

        updated = 0
        failed = 0
        skipped = 0

        for i in range(0, len(rows), batch_size):
            batch = rows[i : i + batch_size]
            texts = [f"{r[1]}: {r[2]}" for r in batch]
            ids = [r[0] for r in batch]

            embeddings = await self._get_embeddings_batch(texts, batch_size)

            conn = connect(self.db_path)
            cursor = conn.cursor()

            for skill_id, emb in zip(ids, embeddings):
                if emb:
                    cursor.execute(
                        """
                        UPDATE skill_memory 
                        SET embedding = ?, embedding_model = ?, embedding_dim = ?
                        WHERE id = ?
                    """,
                        (json.dumps(emb), self.embeddings_model, len(emb), skill_id),
                    )
                    updated += 1
                else:
                    failed += 1

            conn.commit()
            conn.close()

            if self.embeddings_provider != "local" and i + batch_size < len(rows):
                await asyncio.sleep(0.1)

        return {"updated": updated, "failed": failed, "skipped": skipped, "total": len(rows)}

    async def reembed_all(self, batch_size: int = 50) -> dict[str, Any]:
        """
        Полная миграция: пересчитывает эмбеддинги для фактов и навыков.

        Args:
            batch_size: Размер батча для обработки

        Returns:
            Общая статистика миграции
        """
        print(f"🔄 Начинаем миграцию эмбеддингов на модель: {self.embeddings_model}")

        facts_result = await self.reembed_all_facts(batch_size)
        print(f"   ✅ Факты: обновлено {facts_result['updated']}, ошибок {facts_result['failed']}")

        skills_result = await self.reembed_all_skills(batch_size)
        print(
            f"   ✅ Навыки: обновлено {skills_result['updated']}, ошибок {skills_result['failed']}"
        )

        return {
            "facts": facts_result,
            "skills": skills_result,
            "total_updated": facts_result["updated"] + skills_result["updated"],
            "total_failed": facts_result["failed"] + skills_result["failed"],
        }

    async def get_embedding_stats(self) -> dict[str, Any]:
        """
        Возвращает подробную статистику по эмбеддингам в базе данных.
        """
        conn = connect(self.db_path)
        cursor = conn.cursor()

        # Статистика по facts
        cursor.execute("""
            SELECT 
                COUNT(*) as total,
                COUNT(embedding) as with_embedding,
                COUNT(CASE WHEN embedding_model IS NOT NULL THEN 1 END) as with_model,
                AVG(embedding_dim) as avg_dim
            FROM facts
        """)
        facts_stats = cursor.fetchone()

        # Статистика по skill_memory
        cursor.execute("""
            SELECT 
                COUNT(*) as total,
                COUNT(embedding) as with_embedding,
                COUNT(CASE WHEN embedding_model IS NOT NULL THEN 1 END) as with_model,
                AVG(embedding_dim) as avg_dim
            FROM skill_memory
        """)
        skills_stats = cursor.fetchone()

        # Распределение по моделям
        cursor.execute("""
            SELECT embedding_model, embedding_dim, COUNT(*) 
            FROM facts 
            WHERE embedding IS NOT NULL 
            GROUP BY embedding_model, embedding_dim
        """)
        facts_by_model = cursor.fetchall()

        cursor.execute("""
            SELECT embedding_model, embedding_dim, COUNT(*) 
            FROM skill_memory 
            WHERE embedding IS NOT NULL 
            GROUP BY embedding_model, embedding_dim
        """)
        skills_by_model = cursor.fetchall()

        conn.close()

        return {
            "facts": {
                "total": facts_stats[0],
                "with_embedding": facts_stats[1],
                "with_model_info": facts_stats[2],
                "avg_dimension": round(facts_stats[3] or 0),
                "by_model": [{"model": m, "dim": d, "count": c} for m, d, c in facts_by_model],
            },
            "skills": {
                "total": skills_stats[0],
                "with_embedding": skills_stats[1],
                "with_model_info": skills_stats[2],
                "avg_dimension": round(skills_stats[3] or 0),
                "by_model": [{"model": m, "dim": d, "count": c} for m, d, c in skills_by_model],
            },
            "current_model": self.embeddings_model,
            "current_provider": self.embeddings_provider,
        }

    async def build_context_prompt(
        self,
        query: str,
        session_id: str,
        max_facts: int = 5,
        max_conversations: int = 5,
        max_cross_session: int = 5,
    ) -> str:
        """
        Строит контекстный промпт для LLM на основе релевантной памяти.
        Это основной метод для интеграции памяти в диалог.

        Кросс-сессионный recall (I5): топ-результаты по всем источникам,
        контекст текущей сессии дополняется сообщениями смежных сессий.
        """
        parts = []

        # 1. Топ-результаты recall по всем источникам (факты, диалоги, задачи, результаты)
        recalled = await self.recall(query, limit=max_facts)
        if recalled:
            parts.append("## Релевантная информация из памяти:")
            for i, item in enumerate(recalled, 1):
                parts.append(
                    f"{i}. [{item['source']}] {item['content'][:200]} (релевантность: {item['score']:.2f})"
                )

        # 2. Контекст текущей сессии, дополненный сообщениями смежных сессий
        recent = self.get_recent_conversations(
            session_id, limit=max_conversations, min_importance=4
        )
        cross = self.get_recent_conversations_across_sessions(
            limit=max_cross_session, exclude_session_id=session_id, min_importance=4
        )
        if recent or cross:
            parts.append("\n## Контекст текущей сессии:")
            for conv in recent:
                parts.append(f"- {conv['role']}: {conv['content'][:200]}...")
            for conv in cross:
                parts.append(
                    f"- [сессия {conv['session_id']}] {conv['role']}: {conv['content'][:200]}..."
                )

        return "\n".join(parts) if parts else ""
