"""
Менеджер долговременной памяти агента.
Использует SQLite для хранения и embeddings для семантического поиска.
Поддерживает версионирование эмбеддингов, батчинг, локальные модели и миграцию.
"""

import sqlite3
import json
import asyncio
from datetime import datetime, timedelta
from typing import List, Dict, Any, Optional, Tuple
from pathlib import Path
import numpy as np
from openai import AsyncOpenAI

from config import (
    EMBEDDINGS_PROVIDER, EMBEDDINGS_MODEL, EMBEDDINGS_BASE_URL, EMBEDDINGS_API_KEY,
    LOCAL_EMBEDDINGS_MODEL,
    IMPORTANCE_CLASSIFIER_MODEL, LLM_MODEL, LLM_BASE_URL, LLM_API_KEY
)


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
            api_key=EMBEDDINGS_API_KEY,
            base_url=EMBEDDINGS_BASE_URL
        )
        self.embeddings_model = EMBEDDINGS_MODEL
        self.embeddings_provider = EMBEDDINGS_PROVIDER
        
        # Клиент для локальных embeddings (sentence-transformers)
        self._local_embeddings_model = None
        self._local_model_name = LOCAL_EMBEDDINGS_MODEL
        
        # Клиент для классификации важности
        self.llm_client = AsyncOpenAI(
            api_key=LLM_API_KEY,
            base_url=LLM_BASE_URL
        )
        self.classifier_model = IMPORTANCE_CLASSIFIER_MODEL
        
        self._init_db()
    
    def _get_local_embeddings_model(self):
        """Ленивая инициализация локальной модели эмбеддингов."""
        if self._local_embeddings_model is None:
            try:
                from sentence_transformers import SentenceTransformer
                print(f"🔄 Загрузка локальной модели эмбеддингов: {self._local_model_name}")
                self._local_embeddings_model = SentenceTransformer(self._local_model_name)
                print(f"✅ Локальная модель загружена успешно")
            except ImportError:
                print("⚠️ sentence-transformers не установлен. Установите: pip install sentence-transformers")
                self._local_embeddings_model = False  # Маркер что попытка была
            except Exception as e:
                print(f"⚠️ Ошибка загрузки локальной модели: {e}")
                self._local_embeddings_model = False
        return self._local_embeddings_model
    
    def _init_db(self):
        """Инициализирует базу данных с версионированием эмбеддингов."""
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        
        # Таблица для хранения фактов и важной информации
        cursor.execute("""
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
            )
        """)
        
        # Миграция: добавляем колонки для версионирования, если их нет
        cursor.execute("PRAGMA table_info(facts)")
        columns = [col[1] for col in cursor.fetchall()]
        if "embedding_model" not in columns:
            cursor.execute("ALTER TABLE facts ADD COLUMN embedding_model TEXT")
        if "embedding_dim" not in columns:
            cursor.execute("ALTER TABLE facts ADD COLUMN embedding_dim INTEGER")
        
        # Таблица для истории диалогов (среднесрочная память)
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS conversations (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                session_id TEXT,
                role TEXT NOT NULL,
                content TEXT NOT NULL,
                importance INTEGER DEFAULT 3,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                metadata TEXT
            )
        """)
        
        # Таблица для информации о навыках
        cursor.execute("""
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
            )
        """)
        
        # Миграция для skill_memory
        cursor.execute("PRAGMA table_info(skill_memory)")
        columns = [col[1] for col in cursor.fetchall()]
        if "embedding_model" not in columns:
            cursor.execute("ALTER TABLE skill_memory ADD COLUMN embedding_model TEXT")
        if "embedding_dim" not in columns:
            cursor.execute("ALTER TABLE skill_memory ADD COLUMN embedding_dim INTEGER")
        
        # Индексы для быстрого поиска
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_facts_importance ON facts(importance)")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_facts_category ON facts(category)")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_facts_embedding_model ON facts(embedding_model)")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_conversations_session ON conversations(session_id)")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_skill_name ON skill_memory(skill_name)")
        cursor.execute("CREATE INDEX IF NOT EXISTS idx_skill_embedding_model ON skill_memory(embedding_model)")
        
        conn.commit()
        conn.close()
    
    async def _get_embedding(self, text: str) -> List[float]:
        """Получает embedding для текста через API или локальную модель."""
        # Локальные embeddings
        if self.embeddings_provider == "local":
            return await self._get_local_embedding(text)
        
        # API embeddings
        try:
            # Для Yandex Cloud и других провайдеров, которые не поддерживают embeddings,
            # отключаем их использование
            if self.embeddings_provider == "openai" and "yandex" in self.embeddings_client.base_url.lower():
                # Yandex Cloud не поддерживает embeddings API
                return []
            
            response = await self.embeddings_client.embeddings.create(
                model=self.embeddings_model,
                input=text,
                encoding_format="float"
            )
            return response.data[0].embedding
        except Exception as e:
            print(f"⚠️ Ошибка получения embedding (модель: {self.embeddings_model}, провайдер: {self.embeddings_provider}): {e}")
            return []
    
    async def _get_local_embedding(self, text: str) -> List[float]:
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
    
    async def _get_embeddings_batch(self, texts: List[str], batch_size: int = 50) -> List[List[float]]:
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
            batch = texts[i:i + batch_size]
            try:
                # Для Yandex Cloud - отключаем
                if self.embeddings_provider == "openai" and "yandex" in self.embeddings_client.base_url.lower():
                    return [[] for _ in texts]
                
                response = await self.embeddings_client.embeddings.create(
                    model=self.embeddings_model,
                    input=batch,
                    encoding_format="float"
                )
                # Сохраняем порядок
                batch_embeddings = [d.embedding for d in sorted(response.data, key=lambda x: x.index)]
                all_embeddings.extend(batch_embeddings)
            except Exception as e:
                print(f"⚠️ Ошибка батчинга embeddings (батч {i//batch_size + 1}): {e}")
                # Заполняем пустыми для сохранения порядка
                all_embeddings.extend([[] for _ in batch])
        
        return all_embeddings
    
    async def _get_local_embeddings_batch(self, texts: List[str], batch_size: int = 32) -> List[List[float]]:
        """Получает локальные embeddings батчами."""
        model = self._get_local_embeddings_model()
        if not model:
            return [[] for _ in texts]
        
        try:
            loop = asyncio.get_event_loop()
            # sentence-transformers поддерживает батчинг нативно
            embeddings = await loop.run_in_executor(
                None, 
                lambda: model.encode(texts, batch_size=batch_size, show_progress_bar=False)
            )
            return embeddings.tolist()
        except Exception as e:
            print(f"⚠️ Ошибка батчинга локальных embeddings: {e}")
            return [[] for _ in texts]
    
    def _cosine_similarity(self, vec1: List[float], vec2: List[float]) -> float:
        """Вычисляет косинусное сходство между двумя векторами."""
        if not vec1 or not vec2:
            return 0.0
        v1 = np.array(vec1)
        v2 = np.array(vec2)
        return float(np.dot(v1, v2) / (np.linalg.norm(v1) * np.linalg.norm(v2)))
    
    async def classify_importance(self, content: str, context: str = "") -> int:
        """
        Использует LLM для классификации важности информации (1-10).
        1-3: Малозначимая (удалить через неделю)
        4-6: Средняя (хранить месяц)
        7-10: Важная (хранить долго)
        """
        prompt = f"""Оцени важность следующей информации для долговременной памяти AI-агента по шкале 1-10.

Информация: {content}
Контекст: {context}

Критерии оценки:
- 1-3: Временная/служебная информация — приветствия, благодарности, подтверждения ("ок", "понял"), мелкие уточнения, повседневная рутина.
- 4-6: Полезная операционная информация — настройки, предпочтения пользователя, рабочие процессы, промежуточные результаты, инструкции.
- 7-10: Критически важная информация — факты о пользователе (имя, роль, цели), УСПЕШНЫЕ РЕШЕНИЯ ПРОБЛЕМ, ошибки и способы их исправления, важные навыки и паттерны, ключевые решения архитектуры.

ВАЖНО: Ошибки, сбои, критические проблемы И ИХ РЕШЕНИЯ — это всегда 7-10, так как они помогают избежать повторения проблем в будущем.

Ответь ТОЛЬКО числом от 1 до 10."""

        # Retry logic for flaky reasoning models
        max_retries = 3
        for attempt in range(max_retries):
            try:
                response = await self.llm_client.chat.completions.create(
                    model=self.classifier_model,
                    messages=[{"role": "user", "content": prompt}],
                    temperature=0.1,
                    max_tokens=400  # Increased for reasoning models (Nemotron, DeepSeek-R1, etc.)
                )
                
                # Проверяем, что content не None
                response_content = response.choices[0].message.content
                if response_content is None:
                    # Empty content - likely hit reasoning token limit
                    if attempt < max_retries - 1:
                        continue  # Retry
                    print("⚠️ LLM вернул пустой ответ при классификации важности (после ретраев)")
                    return 5  # По умолчанию средняя важность
                
                importance_str = response_content.strip()
                if not importance_str or not any(c.isdigit() for c in importance_str):
                    if attempt < max_retries - 1:
                        continue  # Retry
                    return 5  # Если нет цифр - возвращаем дефолт
                
                importance = int(''.join(filter(str.isdigit, importance_str)))
                return max(1, min(10, importance))
            except Exception as e:
                if attempt < max_retries - 1:
                    continue  # Retry on exception
                print(f"⚠️ Ошибка классификации важности: {e}")
                return 5  # По умолчанию средняя важность
        
        return 5  # Fallback
    
    async def add_fact(
        self, 
        content: str, 
        category: str = "general",
        importance: Optional[int] = None,
        metadata: Optional[Dict[str, Any]] = None
    ) -> int:
        """Добавляет факт в долговременную память с версионированием эмбеддинга."""
        if importance is None:
            importance = await self.classify_importance(content, category)
        
        embedding = await self._get_embedding(content)
        embedding_blob = json.dumps(embedding) if embedding else None
        embedding_model = self.embeddings_model if embedding else None
        embedding_dim = len(embedding) if embedding else None
        
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        
        cursor.execute("""
            INSERT INTO facts (content, category, importance, embedding, embedding_model, embedding_dim, metadata)
            VALUES (?, ?, ?, ?, ?, ?, ?)
        """, (
            content,
            category,
            importance,
            embedding_blob,
            embedding_model,
            embedding_dim,
            json.dumps(metadata) if metadata else None
        ))
        
        fact_id = cursor.lastrowid
        conn.commit()
        conn.close()
        
        return fact_id
    
    async def search_facts(
        self, 
        query: str, 
        limit: int = 5,
        min_importance: int = 4,
        category: Optional[str] = None,
        require_same_model: bool = True
    ) -> List[Dict[str, Any]]:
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
        
        conn = sqlite3.connect(self.db_path)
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
            fact_id, content, cat, importance, embedding_blob, stored_model, stored_dim, metadata = row
            if not embedding_blob:
                continue
            
            fact_embedding = json.loads(embedding_blob)
            
            # Дополнительная проверка размерности
            if stored_dim and len(fact_embedding) != stored_dim:
                print(f"⚠️ Факт #{fact_id}: размерность эмбеддинга не совпадает ({len(fact_embedding)} vs {stored_dim})")
                continue
            
            similarity = self._cosine_similarity(query_embedding, fact_embedding)
            
            results.append({
                "id": fact_id,
                "content": content,
                "category": cat,
                "importance": importance,
                "similarity": similarity,
                "metadata": json.loads(metadata) if metadata else {}
            })
        
        # Обновляем статистику доступа для найденных фактов
        for result in sorted(results, key=lambda x: x["similarity"], reverse=True)[:limit]:
            cursor.execute("""
                UPDATE facts 
                SET last_accessed = CURRENT_TIMESTAMP, access_count = access_count + 1
                WHERE id = ?
            """, (result["id"],))
        
        conn.commit()
        conn.close()
        
        # Сортируем по сходству и возвращаем топ-N
        return sorted(results, key=lambda x: x["similarity"], reverse=True)[:limit]
    
    async def add_conversation(
        self,
        session_id: str,
        role: str,
        content: str,
        metadata: Optional[Dict[str, Any]] = None
    ):
        """Добавляет сообщение в историю диалогов."""
        # Классифицируем важность сообщения
        importance = await self.classify_importance(content, f"Роль: {role}")
        
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        
        cursor.execute("""
            INSERT INTO conversations (session_id, role, content, importance, metadata)
            VALUES (?, ?, ?, ?, ?)
        """, (
            session_id,
            role,
            content,
            importance,
            json.dumps(metadata) if metadata else None
        ))
        
        conn.commit()
        conn.close()
    
    def get_recent_conversations(
        self,
        session_id: str,
        limit: int = 10,
        min_importance: int = 3
    ) -> List[Dict[str, Any]]:
        """Получает последние N сообщений из текущей сессии."""
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        
        cursor.execute("""
            SELECT role, content, importance, created_at, metadata
            FROM conversations
            WHERE session_id = ? AND importance >= ?
            ORDER BY created_at DESC
            LIMIT ?
        """, (session_id, min_importance, limit))
        
        rows = cursor.fetchall()
        conn.close()
        
        conversations = []
        for role, content, importance, created_at, metadata in rows:
            conversations.append({
                "role": role,
                "content": content,
                "importance": importance,
                "created_at": created_at,
                "metadata": json.loads(metadata) if metadata else {}
            })
        
        return list(reversed(conversations))  # Возвращаем в хронологическом порядке
    
    async def add_skill_usage(
        self,
        skill_name: str,
        usage_context: str,
        result: str,
        success: bool
    ):
        """Сохраняет информацию об использовании навыка с версионированием эмбеддинга."""
        embedding = await self._get_embedding(f"{skill_name}: {usage_context}")
        embedding_blob = json.dumps(embedding) if embedding else None
        embedding_model = self.embeddings_model if embedding else None
        embedding_dim = len(embedding) if embedding else None
        
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        
        # Проверяем, есть ли уже запись об этом навыке в похожем контексте
        cursor.execute("""
            SELECT id, use_count FROM skill_memory
            WHERE skill_name = ? AND usage_context = ?
        """, (skill_name, usage_context))
        
        existing = cursor.fetchone()
        
        if existing:
            # Обновляем существующую запись
            cursor.execute("""
                UPDATE skill_memory
                SET result = ?, success = ?, last_used = CURRENT_TIMESTAMP, use_count = use_count + 1
                WHERE id = ?
            """, (result, success, existing[0]))
        else:
            # Создаём новую запись
            cursor.execute("""
                INSERT INTO skill_memory (skill_name, usage_context, result, success, embedding, embedding_model, embedding_dim)
                VALUES (?, ?, ?, ?, ?, ?, ?)
            """, (skill_name, usage_context, result, success, embedding_blob, embedding_model, embedding_dim))
        
        conn.commit()
        conn.close()
    
    async def get_skill_context(self, skill_name: str, query: str = "") -> List[Dict[str, Any]]:
        """Получает контекст предыдущего использования навыка."""
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        
        if query:
            # Семантический поиск по контексту использования
            query_embedding = await self._get_embedding(query)
            if not query_embedding:
                return []
            
            cursor.execute("""
                SELECT usage_context, result, success, embedding, embedding_model, embedding_dim, use_count, last_used
                FROM skill_memory
                WHERE skill_name = ? AND success = 1 AND embedding_model = ?
                ORDER BY last_used DESC
                LIMIT 10
            """, (skill_name, self.embeddings_model))
            
            rows = cursor.fetchall()
            results = []
            
            for usage_context, result, success, embedding_blob, stored_model, stored_dim, use_count, last_used in rows:
                if not embedding_blob:
                    continue
                
                skill_embedding = json.loads(embedding_blob)
                
                if stored_dim and len(skill_embedding) != stored_dim:
                    continue
                
                similarity = self._cosine_similarity(query_embedding, skill_embedding)
                
                results.append({
                    "usage_context": usage_context,
                    "result": result,
                    "success": bool(success),
                    "use_count": use_count,
                    "last_used": last_used,
                    "similarity": similarity
                })
            
            conn.close()
            return sorted(results, key=lambda x: x["similarity"], reverse=True)[:3]
        else:
            # Просто последние успешные использования
            cursor.execute("""
                SELECT usage_context, result, success, use_count, last_used
                FROM skill_memory
                WHERE skill_name = ? AND success = 1
                ORDER BY last_used DESC
                LIMIT 3
            """, (skill_name,))
            
            rows = cursor.fetchall()
            conn.close()
            
            return [{
                "usage_context": usage_context,
                "result": result,
                "success": bool(success),
                "use_count": use_count,
                "last_used": last_used
            } for usage_context, result, success, use_count, last_used in rows]
    
    async def cleanup_old_data(self, days_threshold: int = 30):
        """
        Очищает устаревшие данные:
        - Удаляет малозначимые факты старше N дней
        - Удаляет старые диалоги с низкой важностью
        - Сохраняет важную информацию
        """
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        
        cutoff_date = (datetime.now() - timedelta(days=days_threshold)).isoformat()
        
        # Удаляем малозначимые факты
        cursor.execute("""
            DELETE FROM facts
            WHERE importance <= 3 
            AND created_at < ?
            AND access_count < 2
        """, (cutoff_date,))
        
        deleted_facts = cursor.rowcount
        
        # Удаляем старые диалоги с низкой важностью
        cursor.execute("""
            DELETE FROM conversations
            WHERE importance <= 3
            AND created_at < ?
        """, (cutoff_date,))
        
        deleted_conversations = cursor.rowcount
        
        conn.commit()
        conn.close()
        
        return {
            "deleted_facts": deleted_facts,
            "deleted_conversations": deleted_conversations,
            "cutoff_date": cutoff_date
        }
    
    async def get_memory_summary(self) -> Dict[str, Any]:
        """Возвращает статистику по памяти."""
        conn = sqlite3.connect(self.db_path)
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
        
        cursor.execute("SELECT DISTINCT embedding_model FROM facts WHERE embedding_model IS NOT NULL")
        fact_models = [r[0] for r in cursor.fetchall()]
        
        cursor.execute("SELECT DISTINCT embedding_model FROM skill_memory WHERE embedding_model IS NOT NULL")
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
                "current_provider": self.embeddings_provider
            }
        }
    
    async def check_embedding_compatibility(self) -> Dict[str, Any]:
        """
        Проверяет совместимость текущей модели эмбеддингов с сохраненными векторами.
        Возвращает информацию о сохраненных моделях и нужна ли миграция.
        """
        conn = sqlite3.connect(self.db_path)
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
            stored_models.append({
                "table": "facts",
                "model": model,
                "dim": dim,
                "count": count
            })
            if model != current_model or (dim and current_dim and dim != current_dim):
                needs_migration = True
        
        for model, dim, count in skills_rows:
            stored_models.append({
                "table": "skill_memory",
                "model": model,
                "dim": dim,
                "count": count
            })
            if model != current_model or (dim and current_dim and dim != current_dim):
                needs_migration = True
        
        return {
            "current_model": current_model,
            "current_dim": current_dim,
            "stored_models": stored_models,
            "needs_migration": needs_migration,
            "total_vectors": sum(m["count"] for m in stored_models)
        }
    
    async def reembed_all_facts(self, batch_size: int = 50) -> Dict[str, int]:
        """
        Пересчитывает эмбеддинги для всех фактов текущей моделью.
        Использует батчинг для эффективности.
        
        Args:
            batch_size: Размер батча для обработки
            
        Returns:
            Статистика обновления
        """
        conn = sqlite3.connect(self.db_path)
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
            batch = rows[i:i + batch_size]
            texts = [r[1] for r in batch]
            ids = [r[0] for r in batch]
            
            # Получаем эмбеддинги батчем
            embeddings = await self._get_embeddings_batch(texts, batch_size)
            
            conn = sqlite3.connect(self.db_path)
            cursor = conn.cursor()
            
            for fact_id, emb in zip(ids, embeddings):
                if emb:
                    cursor.execute("""
                        UPDATE facts 
                        SET embedding = ?, embedding_model = ?, embedding_dim = ?
                        WHERE id = ?
                    """, (json.dumps(emb), self.embeddings_model, len(emb), fact_id))
                    updated += 1
                else:
                    failed += 1
            
            conn.commit()
            conn.close()
            
            # Небольшая пауза между батчами для API rate limits
            if self.embeddings_provider != "local" and i + batch_size < len(rows):
                await asyncio.sleep(0.1)
        
        return {"updated": updated, "failed": failed, "skipped": skipped, "total": len(rows)}
    
    async def reembed_all_skills(self, batch_size: int = 50) -> Dict[str, int]:
        """
        Пересчитывает эмбеддинги для всех записей skill_memory текущей моделью.
        
        Args:
            batch_size: Размер батча для обработки
            
        Returns:
            Статистика обновления
        """
        conn = sqlite3.connect(self.db_path)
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
            batch = rows[i:i + batch_size]
            texts = [f"{r[1]}: {r[2]}" for r in batch]
            ids = [r[0] for r in batch]
            
            embeddings = await self._get_embeddings_batch(texts, batch_size)
            
            conn = sqlite3.connect(self.db_path)
            cursor = conn.cursor()
            
            for skill_id, emb in zip(ids, embeddings):
                if emb:
                    cursor.execute("""
                        UPDATE skill_memory 
                        SET embedding = ?, embedding_model = ?, embedding_dim = ?
                        WHERE id = ?
                    """, (json.dumps(emb), self.embeddings_model, len(emb), skill_id))
                    updated += 1
                else:
                    failed += 1
            
            conn.commit()
            conn.close()
            
            if self.embeddings_provider != "local" and i + batch_size < len(rows):
                await asyncio.sleep(0.1)
        
        return {"updated": updated, "failed": failed, "skipped": skipped, "total": len(rows)}
    
    async def reembed_all(self, batch_size: int = 50) -> Dict[str, Any]:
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
        print(f"   ✅ Навыки: обновлено {skills_result['updated']}, ошибок {skills_result['failed']}")
        
        return {
            "facts": facts_result,
            "skills": skills_result,
            "total_updated": facts_result["updated"] + skills_result["updated"],
            "total_failed": facts_result["failed"] + skills_result["failed"]
        }
    
    async def get_embedding_stats(self) -> Dict[str, Any]:
        """
        Возвращает подробную статистику по эмбеддингам в базе данных.
        """
        conn = sqlite3.connect(self.db_path)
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
                "by_model": [
                    {"model": m, "dim": d, "count": c} 
                    for m, d, c in facts_by_model
                ]
            },
            "skills": {
                "total": skills_stats[0],
                "with_embedding": skills_stats[1],
                "with_model_info": skills_stats[2],
                "avg_dimension": round(skills_stats[3] or 0),
                "by_model": [
                    {"model": m, "dim": d, "count": c} 
                    for m, d, c in skills_by_model
                ]
            },
            "current_model": self.embeddings_model,
            "current_provider": self.embeddings_provider
        }
    
    async def build_context_prompt(
        self,
        query: str,
        session_id: str,
        max_facts: int = 5,
        max_conversations: int = 5
    ) -> str:
        """
        Строит контекстный промпт для LLM на основе релевантной памяти.
        Это основной метод для интеграции памяти в диалог.
        """
        parts = []
        
        # 1. Релевантные факты из долговременной памяти
        facts = await self.search_facts(query, limit=max_facts, min_importance=5)
        if facts:
            parts.append("## Релевантная информация из памяти:")
            for i, fact in enumerate(facts, 1):
                parts.append(f"{i}. [{fact['category']}] {fact['content']} (важность: {fact['importance']}/10)")
        
        # 2. Недавние важные диалоги из текущей сессии
        recent = self.get_recent_conversations(session_id, limit=max_conversations, min_importance=4)
        if recent:
            parts.append("\n## Контекст текущей сессии:")
            for conv in recent:
                parts.append(f"- {conv['role']}: {conv['content'][:200]}...")
        
        return "\n".join(parts) if parts else ""
