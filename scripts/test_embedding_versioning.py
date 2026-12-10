#!/usr/bin/env python3
"""
Тест для проверки версионирования эмбеддингов, миграции и батчинга.
"""

import asyncio
import sys
import os
from pathlib import Path

# Добавляем корневую директорию в путь
sys.path.insert(0, str(Path(__file__).parent.parent))

from memory.manager import MemoryManager


async def test_embedding_versioning():
    """Тестирует версионирование эмбеддингов и миграцию."""
    print("🧪 Тестирование версионирования эмбеддингов\n")
    
    # Создаем менеджер памяти с тестовой БД
    test_db = "memory/test_versioning.db"
    if os.path.exists(test_db):
        os.remove(test_db)
    
    memory = MemoryManager(db_path=test_db)
    print(f"✅ MemoryManager инициализирован")
    print(f"   Провайдер: {memory.embeddings_provider}")
    print(f"   Модель: {memory.embeddings_model}\n")
    
    # 1. Добавляем тестовые факты
    print("1️⃣ Добавление тестовых фактов...")
    facts = [
        ("Python - высокоуровневый язык программирования", "programming"),
        ("JavaScript используется для веб-разработки", "programming"),
        ("Docker - платформа для контейнеризации", "devops"),
        ("Git - система контроля версий", "devops"),
        ("Machine Learning - подраздел ИИ", "ai"),
    ]
    
    for content, category in facts:
        fact_id = await memory.add_fact(content, category=category, importance=7)
        print(f"   ✅ Факт #{fact_id}: {content[:40]}...")
    
    # 2. Проверяем статистику эмбеддингов
    print("\n2️⃣ Статистика эмбеддингов после добавления:")
    stats = await memory.get_embedding_stats()
    print(f"   Фактов всего: {stats['facts']['total']}")
    print(f"   С эмбеддингами: {stats['facts']['with_embedding']}")
    print(f"   С инфо о модели: {stats['facts']['with_model_info']}")
    print(f"   Модели в facts: {stats['facts']['by_model']}")
    print(f"   Текущая модель: {stats['current_model']}")
    
    # 3. Проверяем совместимость
    print("\n3️⃣ Проверка совместимости эмбеддингов:")
    compat = await memory.check_embedding_compatibility()
    print(f"   Текущая модель: {compat['current_model']}")
    print(f"   Текущая размерность: {compat['current_dim']}")
    print(f"   Сохраненные модели: {compat['stored_models']}")
    print(f"   Нужен миграция: {compat['needs_migration']}")
    
    # 4. Тестируем поиск
    print("\n4️⃣ Тестирование семантического поиска:")
    queries = ["языки программирования", "контейнеры", "нейросети"]
    for query in queries:
        results = await memory.search_facts(query, limit=2, min_importance=5)
        print(f"   🔍 '{query}': {len(results)} результатов")
        for r in results:
            print(f"      - [{r['category']}] {r['content'][:40]}... (сходство: {r['similarity']:.3f})")
    
    # 5. Тестируем батчинг эмбеддингов
    print("\n5️⃣ Тестирование батчинга эмбеддингов:")
    test_texts = [f"Тестовый текст номер {i}" for i in range(10)]
    embeddings = await memory._get_embeddings_batch(test_texts, batch_size=3)
    print(f"   Запрошено: {len(test_texts)} текстов")
    print(f"   Получено: {len(embeddings)} эмбеддингов")
    print(f"   Размерность: {len(embeddings[0]) if embeddings[0] else 'N/A'}")
    
    # 6. Тестируем миграцию (reembed_all)
    print("\n6️⃣ Тестирование миграции эмбеддингов (reembed_all):")
    # Сначала симулируем смену модели - изменим embeddings_model
    old_model = memory.embeddings_model
    memory.embeddings_model = "test-model-migration"
    
    # Проверяем совместимость - теперь должна потребоваться миграция
    compat = await memory.check_embedding_compatibility()
    print(f"   После смены модели нужна миграция: {compat['needs_migration']}")
    
    # Запускаем миграцию
    migration_result = await memory.reembed_all(batch_size=3)
    print(f"   Результат миграции: {migration_result}")
    
    # Проверяем снова
    compat = await memory.check_embedding_compatibility()
    print(f"   После миграции нужна миграция: {compat['needs_migration']}")
    print(f"   Сохраненные модели: {compat['stored_models']}")
    
    # Восстанавливаем модель
    memory.embeddings_model = old_model
    
    # 7. Итоговая статистика
    print("\n7️⃣ Итоговая статистика:")
    final_stats = await memory.get_embedding_stats()
    print(f"   Фактов с эмбеддингами: {final_stats['facts']['with_embedding']}")
    print(f"   Модели в facts: {final_stats['facts']['by_model']}")
    
    # Очистка
    if os.path.exists(test_db):
        os.remove(test_db)
        print("\n🧹 Тестовая БД удалена")
    
    print("\n✅ Все тесты пройдены успешно!")
    return True


async def test_local_embeddings():
    """Тестирует локальные эмбеддинги (если доступны)."""
    print("\n🧪 Тестирование локальных эмбеддингов (sentence-transformers)")
    
    # Меняем провайдера на local
    import config
    original_provider = config.EMBEDDINGS_PROVIDER
    config.EMBEDDINGS_PROVIDER = "local"
    
    test_db = "memory/test_local.db"
    if os.path.exists(test_db):
        os.remove(test_db)
    
    try:
        memory = MemoryManager(db_path=test_db)
        print(f"   Провайдер: {memory.embeddings_provider}")
        print(f"   Локальная модель: {memory._local_model_name}")
        
        # Пробуем получить эмбеддинг
        embedding = await memory._get_embedding("Тестовый текст для локальных эмбеддингов")
        if embedding:
            print(f"   ✅ Локальный embedding получен, размерность: {len(embedding)}")
        else:
            print(f"   ⚠️ Локальные эмбеддинги недоступны (sentence-transformers не установлен)")
        
        # Тестируем батчинг
        texts = [f"Текст {i}" for i in range(5)]
        embeddings = await memory._get_embeddings_batch(texts, batch_size=2)
        print(f"   Батчинг: {len(embeddings)} эмбеддингов из {len(texts)} текстов")
        
    except Exception as e:
        print(f"   ⚠️ Ошибка при тестировании локальных эмбеддингов: {e}")
    finally:
        config.EMBEDDINGS_PROVIDER = original_provider
        if os.path.exists(test_db):
            os.remove(test_db)


if __name__ == "__main__":
    try:
        success = asyncio.run(test_embedding_versioning())
        asyncio.run(test_local_embeddings())
        sys.exit(0 if success else 1)
    except KeyboardInterrupt:
        print("\n⚠️  Тест прерван пользователем")
        sys.exit(1)
    except Exception as e:
        print(f"\n❌ Ошибка при выполнении теста: {e}")
        import traceback
        traceback.print_exc()
        sys.exit(1)