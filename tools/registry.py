"""
Реестр инструментов с ленивой загрузкой и консолидированными вызовами.

Основные инструменты доступны всегда. Расширенные загруются по требованию
через tool_get_available / tool_use, сокращая расход токенов на ~60-70%.
Слэш-имена (memory/search и т.п.) — алиасы пар (category, action) ядра (T006).
"""

import difflib
from typing import Any

# Версия реестра для отслеживания изменений и миграций
REGISTRY_VERSION = "1.0.0"

# === ОСНОВНЫЕ ИНСТРУМЕНТЫ (всегда отправляются LLM) ===
CORE_TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "run_shell",
            "description": "Выполняет shell-команду. Автоматически определяет ОС.",
            "parameters": {
                "type": "object",
                "properties": {
                    "command": {"type": "string", "description": "Shell-команда"},
                    "timeout": {
                        "type": "integer",
                        "description": "Таймаут в секундах",
                        "default": 60,
                    },
                },
                "required": ["command"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "read_file",
            "description": "Читает содержимое файла.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Относительный путь к файлу"},
                    "offset": {
                        "type": "integer",
                        "description": "Номер начальной строки",
                        "default": 0,
                    },
                    "limit": {
                        "type": "integer",
                        "description": "Макс. количество строк",
                        "default": 100,
                    },
                },
                "required": ["path"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "write_file",
            "description": "Создаёт или перезаписывает файл.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Относительный путь"},
                    "content": {"type": "string", "description": "Содержимое файла"},
                    "append": {
                        "type": "boolean",
                        "description": "Дописать в конец",
                        "default": False,
                    },
                },
                "required": ["path", "content"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_dir",
            "description": "Показывает содержимое директории.",
            "parameters": {
                "type": "object",
                "properties": {
                    "path": {"type": "string", "description": "Относительный путь", "default": "."}
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "tool_get_available",
            "description": "Показывает доступные инструменты по категории. Вызывай чтобы узнать какие инструменты есть.",
            "parameters": {
                "type": "object",
                "properties": {
                    "category": {
                        "type": "string",
                        "description": "Категория: browser, memory, task, result, skill",
                    }
                },
                "required": ["category"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "tool_use",
            "description": "Вызывает инструмент из указанной категории. Сначала вызови tool_get_available чтобы узнать доступные действия.",
            "parameters": {
                "type": "object",
                "properties": {
                    "category": {"type": "string", "description": "Категория инструмента"},
                    "action": {
                        "type": "string",
                        "description": "Действие (см. tool_get_available)",
                    },
                    "params": {"type": "object", "description": "Параметры действия"},
                },
                "required": ["category", "action"],
            },
        },
    },
]

# === РАСШИРЕННЫЕ ИНСТРУМЕНТЫ (загружаются по требованию) ===
EXTENDED_TOOLS: dict[str, dict[str, Any]] = {
    "browser": {
        "description": "Инструменты браузера: навигация, поиск Google, извлечение контента",
        "actions": {
            "navigate": {
                "description": "Открывает URL в headless-браузере",
                "params": {"url": {"type": "string", "description": "URL"}},
                "required": ["url"],
            },
            "get_text": {
                "description": "Получает текст со страницы",
                "params": {
                    "selector": {"type": "string", "description": "CSS-селектор", "default": "body"}
                },
            },
            "search_google": {
                "description": "Поиск в Google с антидетект мерами. Возвращает список результатов.",
                "params": {"query": {"type": "string", "description": "Поисковый запрос"}},
                "required": ["query"],
            },
            "extract_content": {
                "description": "Извлекает контент со страницы по URL. ОБЯЗАТЕЛЬНО после browser/search_google!",
                "params": {"url": {"type": "string", "description": "URL страницы"}},
                "required": ["url"],
            },
            "navigate_search_page": {
                "description": "Навигация по страницам поисковой выдачи (next/prev)",
                "params": {
                    "direction": {
                        "type": "string",
                        "description": "next или prev",
                        "default": "next",
                    },
                    "search_engine": {
                        "type": "string",
                        "description": "google, yandex, auto",
                        "default": "auto",
                    },
                },
            },
            "close": {"description": "Закрывает браузер", "params": {}},
        },
    },
    "memory": {
        "description": "Долговременная память: сохранение фактов, поиск по прошлым диалогам",
        "actions": {
            "save": {
                "description": "Сохраняет факт в память",
                "params": {
                    "content": {"type": "string", "description": "Содержимое факта"},
                    "category": {
                        "type": "string",
                        "description": "user_info, solution, preference, skill, general",
                        "default": "general",
                    },
                },
                "required": ["content"],
            },
            "search": {
                "description": "Ищет релевантную информацию ТОЛЬКО по сохранённым фактам (facts). Для поиска по диалогам, задачам и результатам всех сессий используй recall.",
                "params": {
                    "query": {"type": "string", "description": "Поисковый запрос"},
                    "limit": {"type": "integer", "description": "Макс. результатов", "default": 5},
                },
                "required": ["query"],
            },
            "recall": {
                "description": "Кросс-сессионный поиск по всем источникам памяти: факты, диалоги, задачи, результаты (все сессии)",
                "params": {
                    "query": {"type": "string", "description": "Поисковый запрос"},
                    "session_id": {
                        "type": "string",
                        "description": "Ограничить поиск одной сессией (по умолчанию — все сессии)",
                    },
                    "limit": {"type": "integer", "description": "Макс. результатов", "default": 10},
                },
                "required": ["query"],
            },
            "summary": {
                "description": "Статистика по памяти (количество фактов, диалогов)",
                "params": {},
            },
            "cleanup": {
                "description": "Очищает устаревшие данные старше N дней",
                "params": {
                    "days": {
                        "type": "integer",
                        "description": "Удалить старше N дней",
                        "default": 30,
                    }
                },
            },
        },
    },
    "task": {
        "description": "Отслеживание задач: создание, попытки, выводы, статус",
        "actions": {
            "create": {
                "description": "Создаёт задачу для отслеживания",
                "params": {"description": {"type": "string", "description": "Описание задачи"}},
                "required": ["description"],
            },
            "add_attempt": {
                "description": "Фиксирует попытку с результатом",
                "params": {
                    "task_id": {"type": "integer"},
                    "actions_taken": {"type": "array", "items": {"type": "string"}},
                    "result": {"type": "string"},
                    "success": {"type": "boolean"},
                    "error_message": {"type": "string"},
                },
                "required": ["task_id", "actions_taken", "result", "success"],
            },
            "add_insight": {
                "description": "Сохраняет ключевой вывод",
                "params": {
                    "task_id": {"type": "integer"},
                    "content": {"type": "string"},
                    "insight_type": {"type": "string", "default": "learning"},
                },
                "required": ["task_id", "content"],
            },
            "update_status": {
                "description": "Обновляет статус (in_progress, completed, failed, blocked)",
                "params": {"task_id": {"type": "integer"}, "status": {"type": "string"}},
                "required": ["task_id", "status"],
            },
            "get_context": {
                "description": "Получает контекст задачи для продолжения",
                "params": {"task_id": {"type": "integer"}},
                "required": ["task_id"],
            },
            "resume": {
                "description": "Продолжение незавершённой задачи с места остановки: контекст из чекпоинтов, попыток и сохранённых результатов",
                "params": {"task_id": {"type": "integer", "description": "ID задачи"}},
                "required": ["task_id"],
            },
            "list_incomplete": {"description": "Список незавершённых задач", "params": {}},
            "search_similar": {
                "description": "Ищет похожие успешные задачи",
                "params": {
                    "description": {"type": "string"},
                    "limit": {"type": "integer", "default": 5},
                },
                "required": ["description"],
            },
        },
    },
    "result": {
        "description": "Сохранение и получение результатов (поиск, данные, списки)",
        "actions": {
            "save": {
                "description": "СОХРАНЯЕТ результат. ОБЯЗАТЕЛЬНО после поиска/извлечения данных!",
                "params": {
                    "result_type": {
                        "type": "string",
                        "description": "search_results, extracted_data, companies_list, contacts...",
                    },
                    "content": {"type": "string", "description": "Содержимое (JSON)"},
                    "title": {"type": "string"},
                    "task_id": {"type": "integer"},
                    "ttl_hours": {"type": "integer", "default": 24},
                },
                "required": ["result_type", "content"],
            },
            "get": {
                "description": "Получает результат по ID",
                "params": {"result_id": {"type": "integer"}},
                "required": ["result_id"],
            },
            "list": {
                "description": "Список сохранённых результатов сессии",
                "params": {
                    "result_type": {"type": "string"},
                    "limit": {"type": "integer", "default": 10},
                },
            },
            "get_latest": {
                "description": "Последний сохранённый результат",
                "params": {"result_type": {"type": "string"}},
            },
        },
    },
    "skill": {
        "description": "Навыки: специализированные инструкции и скрипты",
        "actions": {
            "get_info": {
                "description": "Получает полную информацию о навыке (инструкции, примеры)",
                "params": {"skill_name": {"type": "string"}},
                "required": ["skill_name"],
            },
            "run_script": {
                "description": "Выполняет скрипт из навыка",
                "params": {
                    "skill_name": {"type": "string"},
                    "script_name": {"type": "string"},
                    "args": {"type": "array", "items": {"type": "string"}, "default": []},
                    "timeout": {"type": "integer", "default": 60},
                },
                "required": ["skill_name", "script_name"],
            },
        },
    },
}

# === СЛЭШ-АЛИАСЫ (T006) ===
# Каноническое имя вида category/action -> (category, action); единый источник — EXTENDED_TOOLS.
ALIASES: dict[str, tuple[str, str]] = {
    f"{category}/{action}": (category, action)
    for category, info in EXTENDED_TOOLS.items()
    for action in info["actions"]
}


def _normalize_tool_name(name: str) -> str:
    """Нормализация имени для сравнения: регистр, `_` <-> `/`."""
    return name.strip().lower().replace("_", "/")


_ALIASES_BY_NORMALIZED: dict[str, tuple[str, str]] = {
    _normalize_tool_name(alias): target for alias, target in ALIASES.items()
}


def resolve_alias(name: str) -> tuple[str, str] | None:
    """Возвращает (category, action) для слэш-имени (memory/search, memory_search...)."""
    return _ALIASES_BY_NORMALIZED.get(_normalize_tool_name(name))


def _known_tool_names() -> list[str]:
    """Все канонические имена: слэш-алиасы + прямые имена ядра."""
    core_names = [tool["function"]["name"] for tool in CORE_TOOLS]
    return list(ALIASES) + core_names


def suggest_tool_names(name: str, limit: int = 3) -> list[str]:
    """1–3 ближайших канонических имени: difflib + совпадение префикса категории."""
    normalized = _normalize_tool_name(name)
    by_normalized = {_normalize_tool_name(n): n for n in _known_tool_names()}
    matches = difflib.get_close_matches(normalized, list(by_normalized), n=limit, cutoff=0.4)
    if not matches:
        # Всегда даём 1–3 «ближайших», даже если имя совсем не похоже
        matches = difflib.get_close_matches(normalized, list(by_normalized), n=limit, cutoff=0.0)
    result = [by_normalized[m] for m in matches]
    if "/" in normalized:
        prefix = normalized.split("/", 1)[0]
        for norm, canonical in by_normalized.items():
            if len(result) >= limit:
                break
            if canonical not in result and norm.startswith(prefix + "/"):
                result.append(canonical)
    return result[:limit]


def unknown_tool_error(name: str) -> dict[str, Any]:
    """Структурированная ошибка «инструмент не найден» с подсказкой (Dispatcher with aliases)."""
    closest = suggest_tool_names(name)
    hint = (
        "Доступные формы: tool_use(category, action, params) "
        "или слэш-имя вида category/action (например, memory/search)"
    )
    if closest:
        hint += f". Ближайшие: {', '.join(closest)}"
    return {"error": f"Неизвестный инструмент: {name}", "hint": hint, "closest": closest}


def get_core_tools() -> list[dict[str, Any]]:
    """Возвращает основные инструменты, всегда доступные LLM."""
    return CORE_TOOLS.copy()


def get_registry_version() -> str:
    """Возвращает текущую версию реестра."""
    return REGISTRY_VERSION


def get_registry_info() -> dict[str, Any]:
    """Возвращает полную информацию о реестре: версию и статистику."""
    return {
        "version": REGISTRY_VERSION,
        "core_tools_count": len(CORE_TOOLS),
        "extended_categories": len(EXTENDED_TOOLS),
        "total_extended_actions": sum(len(cat["actions"]) for cat in EXTENDED_TOOLS.values()),
        "categories": list(EXTENDED_TOOLS.keys()),
    }


def get_alias_catalog() -> str:
    """Список слэш-алиасов по категориям для системного промпта."""
    grouped: dict[str, list[str]] = {}
    for alias in ALIASES:
        grouped.setdefault(alias.split("/", 1)[0], []).append(alias)
    return "\n".join(f"- {cat}: {', '.join(names)}" for cat, names in grouped.items())


def get_tool_catalog() -> str:
    """Возвращает компактный каталог категорий инструментов для системного промпта."""
    lines = ["Доступные категории инструментов (вызови tool_get_available(category) для деталей):"]
    for cat, info in EXTENDED_TOOLS.items():
        aliases = ", ".join(f"{cat}/{action}" for action in info["actions"])
        lines.append(f"- {cat}: {info['description']} ({aliases})")
    lines.append(
        "Вызов: tool_use(category, action, params) или слэш-алиас вида category/action "
        "(например, memory/search)."
    )
    return "\n".join(lines)


def get_category_tools(category: str) -> dict[str, Any] | None:
    """Возвращает полную информацию о категории инструментов."""
    return EXTENDED_TOOLS.get(category)


def list_categories() -> list[str]:
    """Возвращает список всех доступных категорий."""
    return list(EXTENDED_TOOLS.keys())
