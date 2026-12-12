# Open source-конструктор для создания собственных ассистентов на Python v.1.2.3
Автономный AI-агент Ануфрий на Python с долговременной памятью, автоматизацией браузера через CDP/Playwright, трекером задач, и системой навыков.

**Основная идея проекта** - дать инженерам и энтузиастам простую базовую кострукцию мультизадачного LLM агента для пробуждения интереса к теме разработки ИИ-агентов на базе больших языковых моделей.

Структура максимально упрощена, чтобы вы могли за незначительное время переработать модули агента частично или полностью: 
- заменить БД или изменить правила работы с памятью
- усовершенствовать или переписать встроенные навыки
- добавить новые инструменты для работы в интернете
- улучшить обработку модульных скиллов
- оптимизировать работу с LLM


Похвастаться своими результатами, сообщить о багах, обсудить проект или связаться со мной вы можете в [Telegram](https://t.me/itpolice)

Если проект оказался вам полезен, поставьте ему звездочку ⭐️. Спасибо!

С уважением!

__
## Схема проекта
```
AgentAnufry/
├── main.py                 # Gateway + Agent Loop
├── config.py               # Конфигурация
├── requirements.txt        # Зависимости Python
├── console/
│   ├── __init__.py         # Синглтон get_console() / get_input()
│   ├── display.py          # Rich: панели, markdown, подсветка
│   ├── input_handler.py    # Prompt Toolkit: история ввода
│   └── theme.py            # Темы оформления (auto, 8color, truecolor)
├── tools/
│   ├── registry.py         # Реестр инструментов (Lazy Loading)
│   ├── shell.py            # Выполнение команд
│   ├── filesystem.py       # Работа с файлами
│   ├── browser.py          # Управление браузером через CDP
│   ├── memory_tools.py     # Инструменты памяти
│   ├── task_tools.py       # Инструменты трекера задач
│   ├── result_tools.py     # Инструменты работы с результатами
│   └── skills_runner.py    # Запуск навыков
├── memory/
│   ├── schema.py           # Схема БД памяти (facts, conversations, tasks)
│   ├── manager.py          # Менеджер долговременной памяти
│   ├── checkpoints.py      # Чекпоинты цикла агента
│   ├── recall.py           # Кросс-сессионный поиск по памяти
│   ├── resume.py           # Resume задачи с места остановки
│   ├── task_tracker.py     # Трекер задач
│   ├── task_results.py     # Менеджер результатов задач
│   ├── task_lifecycle.py   # Жизненный цикл задач, автосейв
│   ├── agent_memory.db     # SQLite база данных
│   └── README.md           # Документация памяти
├── llm/
│   ├── factory.py          # Фабрика для создания LLM провайдеров
│   ├── provider.py         # Базовый класс для LLM провайдеров
│   ├── errors.py           # Ошибки уровня провайдера
│   └── budget.py           # Бюджет LLM-запросов на сессию
├── skills/
│   ├── loader.py           # Загрузчик навыков
│   ├── README.md           # Документация навыков
│   ├── deep-search-analysis/  # Навык: глубокий анализ выдачи
│   └── mongo-compass/      # Навык: запросы к MongoDB
│       ├── SKILL.md        # Описание навыка
│       ├── scripts/        # Скрипты навыка
│       └── references/     # Справочные материалы
├── tests/                  # Юнит-тесты (pytest)
├── scripts/                # Разовые проверочные скрипты
├── docs/
│   ├── optimization.md            # Оптимизация токенов и скорости
│   ├── MEMORY_QUICKSTART.md       # Документация памяти
│   ├── TASK_TRACKING.md           # Документация трекера задач
│   ├── RESULTS_SYSTEM.md          # Система сохранения результатов
│   ├── SKILLS_ARCHITECTURE.md     # Архитектура навыков
│   ├── DESIGN_SPEC_CONSOLE.md     # Спецификация консоли
│   ├── CROSS_PLATFORM_SUPPORT.md  # Кроссплатформенная поддержка
│   ├── WEB_SEARCH_GUIDE.md        # Руководство по веб-поиску
│   ├── GOOGLE_SEARCH_FIX.md       # Исправления поиска
│   ├── LOCAL_LLM_GUIDE.md         # Настройка локальных LLM
│   ├── EMBEDDINGS_TROUBLESHOOTING.md # Решение проблем с embeddings
│   ├── IMPORTANCE_CLASSIFIER_FIX.md  # Исправления классификатора важности
│   ├── Guide_launching_agent_with_LM_studio.md # Запуск с LM Studio
│   └── YANDEX_CLOUD_SETUP.md      # Настройка Yandex Cloud
└── ...
```
_____

# Запуск

## 1. Настройте конфигурацию
- скопируйте `.env.example` в `.env`
- выберите провайдера LLM (OpenAI, Ollama, LM Studio и др.)
- заполните конфигурацию

### Пример `.env` при работае с API Openrouter:
    ```
    LLM_PROVIDER=openrouter
    LLM_API_KEY=sk-or-v1-...
    LLM_BASE_URL=https://openrouter.ai/api/v1
    LLM_MODEL=nvidia/nemotron-3.5-super-vl:free
    # Легкая модель для классификации важности (не reasoning!)
    IMPORTANCE_CLASSIFIER_MODEL=openai/gpt-4o-mini

    EMBEDDINGS_PROVIDER=openrouter
    EMBEDDINGS_MODEL=text-embedding-3-small
    EMBEDDINGS_BASE_URL=https://openrouter.ai/api/v1
    EMBEDDINGS_API_KEY=sk-or-v1-...

    # ============================================
    # Дополнительные параметры
    # ============================================
    LLM_TEMPERATURE=0.1
    LLM_MAX_TOKENS=4096
    LLM_TIMEOUT=300
    MAX_ITERATIONS=40
    ```
    В `.env.example` вы найдете и другие опциональные параметры.

## 2. Запуск
- утилитой `make` (см. команды в makefile)
- либо по классике:
```
pip install -r requirements.txt
playwright install chromium
python main.py
```
_____
## SEO

---

# AI Agent Framework на Python — Open Source Multi-Agent Assistant

**AgentAnufry** — open source AI agent framework на Python для создания автономных LLM-агентов с долговременной памятью, системой навыков, трекером задач и управлением браузером через CDP/Playwright.

Проект подходит для:
- разработки AI-агентов на Python
- создания autonomous agents
- LLM orchestration
- AI assistants
- browser automation
- agentic workflows
- memory-driven AI systems
- AI task automation
- local AI agents
- multi-tool AI systems

### Ключевые возможности

- 🧠 Long-term memory для AI-агента
- 🌐 Browser automation через Chrome DevTools Protocol
- 🛠 Расширяемая skill-based architecture
- 📂 Работа с файлами и shell-командами
- 📋 Task tracking и сохранение промежуточных результатов
- 🔍 Семантический поиск через embeddings
- 💾 SQLite persistence layer
- ⚡ Lightweight Python AI agent framework
- 🔌 Простое расширение через Python-модули
- 🎨 Красивый терминальный интерфейс (Rich + Prompt Toolkit)

### SEO Keywords

AI agent Python, autonomous AI agent, Python AI framework, open source AI agent, LLM agent framework, browser AI agent, multi-agent system Python, AI assistant Python, long-term memory AI, AI automation framework, agentic AI, local AI agent, AI orchestration, Playwright AI automation, Chrome DevTools Protocol AI, semantic memory AI, GPT agent Python, modular AI agent architecture, AI tools framework, task-oriented AI system.

### Подходит для

- AI engineering
- backend developers
- AI research experiments
- automation engineers
- LLM enthusiasts
- self-hosted AI solutions
- experimental AI systems
- agent-based architectures

---