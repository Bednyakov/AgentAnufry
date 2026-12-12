"""
Агент Ануфрий с полным доступом к shell, файлам и браузеру.
"""

import argparse
import asyncio
import json
import logging
import sys
import uuid
from typing import Any

from config import (
    AGENT_RICH,
    LLM_MAX_TOKENS,
    LLM_PROVIDER,
    LLM_TEMPERATURE,
    LLM_TIMEOUT,
    MAX_ITERATIONS,
    get_provider_config,
)
from console import get_console, get_input
from llm import create_llm_provider
from llm.budget import get_request_budget
from llm.errors import LLMBudgetExceeded
from memory.checkpoints import get_checkpoint_manager
from memory.resume import build_resume_context, list_unfinished_tasks
from memory.task_lifecycle import get_task_lifecycle
from skills.loader import SkillLoader
from tools.args_parser import ToolArgsError, parse_tool_arguments
from tools.browser import (
    browser_close,
    browser_extract_content,
    browser_get_text,
    browser_navigate,
    browser_navigate_search_page,
    browser_search_google,
)
from tools.filesystem import list_dir, read_file, write_file
from tools.memory_tools import get_memory_manager
from tools.registry import (
    get_alias_catalog,
    get_category_tools,
    get_core_tools,
    get_registry_info,
    list_categories,
    resolve_alias,
    unknown_tool_error,
)
from tools.result_tools import (
    get_results_manager,
    result_get,
    result_get_latest,
    result_list,
    result_save,
)
from tools.shell import run_shell
from tools.skills_runner import run_skill_script
from tools.task_tools import (
    task_add_attempt,
    task_add_insight,
    task_create,
    task_get_context,
    task_list_incomplete,
    task_resume,
    task_search_similar,
    task_update_status,
)

# Консоль и ввод
log = logging.getLogger(__name__)
console = get_console(enabled=AGENT_RICH)
user_input = get_input(enabled=AGENT_RICH)

# Инициализация загрузчика навыков
skill_loader = SkillLoader()
skill_loader.scan()

# Инициализация LLM провайдера
provider_config = get_provider_config()
llm_provider = create_llm_provider(
    provider_name=LLM_PROVIDER,
    api_key=provider_config["api_key"],
    base_url=provider_config["base_url"],
    model=provider_config["model"],
    temperature=LLM_TEMPERATURE,
    max_tokens=LLM_MAX_TOKENS,
    timeout=LLM_TIMEOUT,
)

# Информация о registry
registry_info = get_registry_info()

console.print_welcome(
    provider=LLM_PROVIDER,
    base_url=provider_config["base_url"],
    model=provider_config["model"],
    supports_functions=provider_config["supports_functions"],
    registry_version=registry_info["version"],
    core_tools=registry_info["core_tools_count"],
    extended_actions=registry_info["total_extended_actions"],
)

# Основные инструменты — всегда отправляются (6 вместо 24)
TOOLS = get_core_tools()

# Каталог навыков для системного промпта
SKILLS_CATALOG = skill_loader.get_catalog_prompt()

# Примеры вызовов инструментов — валидный JSON (T006, п.3)
TOOL_CALL_EXAMPLES: tuple[str, ...] = (
    '{"name": "memory/search", "arguments": {"query": "ubsoft.ru"}}',
    '{"name": "memory/save", "arguments": {"content": "Пользователь ищет ubsoft.ru", "category": "user_info"}}',
    '{"name": "task/create", "arguments": {"description": "Анализ выдачи Google"}}',
    '{"name": "result/save", "arguments": {"result_type": "search_results", "content": {"urls": ["https://example.com"]}, "title": "Выдача Google"}}',
    '{"name": "tool_use", "arguments": {"category": "browser", "action": "search_google", "params": {"query": "ubsoft.ru"}}}',
    '{"name": "browser/search_google", "arguments": {"query": "ubsoft.ru"}}',
)
TOOL_CALL_EXAMPLES_TEXT = "\n".join(TOOL_CALL_EXAMPLES)

SYSTEM_PROMPT = f"""Ты — агент с доступом к локальной системе и долговременной памятью.

Инструменты:
- run_shell — shell-команды (автоопределение ОС)
- read_file / write_file / list_dir — работа с файлами
- tool_get_available(category) — покажи доступные инструменты в категории
- tool_use(category, action, params) — вызови инструмент из категории

Слэш-алиасы (эквивалент tool_use(category, action, params), вызывай напрямую):
{get_alias_catalog()}

Категории (вызови tool_get_available для деталей):
- browser — навигация, поиск Google, извлечение контента
- memory — сохранение фактов, поиск по памяти
- task — отслеживание задач
- result — сохранение результатов поиска/данных
- skill — специализированные навыки и скрипты

Примеры вызовов (JSON):
{TOOL_CALL_EXAMPLES_TEXT}

Правила:
1. Всегда сохраняй результаты поиска/данных через result/save
2. После browser/search_google ОБЯЗАТЕЛЬНО browser/extract_content для релевантных URL
3. Для сложных задач создавай task/create в начале
4. Не выполняй rm -rf / без подтверждения
{SKILLS_CATALOG}

Рабочая директория: ~/agent-workspace
"""


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    """Разбор аргументов CLI (T005): --resume [task_id] и --no-interactive."""
    parser = argparse.ArgumentParser(prog="main.py", description="Агент Ануфрий")
    parser.add_argument(
        "--resume",
        nargs="?",
        const=True,
        default=None,
        type=int,
        metavar="TASK_ID",
        help="Продолжить незавершённую задачу: с TASK_ID — сразу, без — выбрать из списка",
    )
    parser.add_argument(
        "--no-interactive",
        action="store_true",
        help="Не задавать вопросов (нет TTY, скрипты, CI)",
    )
    return parser.parse_args(argv)


def _is_interactive() -> bool:
    return sys.stdin.isatty() and sys.stdout.isatty()


def _print_unfinished_tasks(tasks: list[dict[str, Any]]) -> None:
    print("Незавершённые задачи:")
    for task in tasks:
        print(
            f"  #{task['id']} [{task['status']}] {task['description']} (остановлена: {task['updated_at']})"
        )


async def _ask_resume_choice(tasks: list[dict[str, Any]]) -> int | None:
    """Спрашивает у пользователя id задачи для продолжения (Enter — новая сессия)."""
    reply = await user_input.get_input("Введите id задачи для продолжения (Enter — новая сессия): ")
    reply = reply.strip()
    if not reply:
        return None
    try:
        task_id = int(reply)
    except ValueError:
        print(f"Некорректный id: {reply!r}. Начинаем новую сессию.")
        return None
    if any(task["id"] == task_id for task in tasks):
        return task_id
    print(f"Задача #{task_id} не в списке незавершённых. Начинаем новую сессию.")
    return None


async def _resolve_resume_task(resume_arg: bool | int | None, interactive: bool) -> int | None:
    """Определяет задачу для resume: флаг --resume, опрос пользователя или новая сессия (I6)."""
    # isinstance(True, int) is True в Python — bool проверяется раньше явного TASK_ID
    if resume_arg is not None and not isinstance(resume_arg, bool):
        return resume_arg
    tasks = list_unfinished_tasks()
    if not tasks:
        if resume_arg is True:
            print("Незавершённых задач нет.")
        return None
    _print_unfinished_tasks(tasks)
    if interactive:
        return await _ask_resume_choice(tasks)
    return None


async def dispatch_tool_use(
    category: str, action: str, params: dict[str, Any], session_id: str
) -> dict[str, Any]:
    """Диспетчеризует вызов tool_use в соответствующий обработчик."""
    params = params or {}  # Защита от None

    if category == "browser":
        if action == "navigate":
            url = params.get("url") or params.get("link") or params.get("page_url", "")
            return await browser_navigate(url)
        elif action == "get_text":
            return await browser_get_text(params.get("selector") or params.get("element", "body"))
        elif action == "search_google":
            query = params.get("query") or params.get("search_query") or params.get("text", "")
            return await browser_search_google(query)
        elif action == "extract_content":
            url = params.get("url") or params.get("link") or params.get("page_url", "")
            return await browser_extract_content(url, params.get("selectors"))
        elif action == "navigate_search_page":
            return await browser_navigate_search_page(
                params.get("direction", "next"), params.get("search_engine", "auto")
            )
        elif action == "close":
            await browser_close()
            return {"success": True}
        else:
            return {"error": f"Неизвестное действие browser/{action}"}

    elif category == "memory":
        manager = get_memory_manager()
        if action == "save":
            content = params.get("content") or params.get("fact") or params.get("text", "")
            fact_id = await manager.add_fact(content, params.get("category", "general"))
            return {"success": True, "fact_id": fact_id}
        elif action == "search":
            query = params.get("query") or params.get("search_query") or params.get("text", "")
            results = await manager.search_facts(query, limit=params.get("limit", 5))
            formatted = [
                {
                    "content": r["content"],
                    "category": r["category"],
                    "importance": r["importance"],
                    "similarity": round(r["similarity"], 3),
                }
                for r in results
            ]
            return {"success": True, "results": formatted, "count": len(formatted)}
        elif action == "recall":
            query = params.get("query") or params.get("search_query") or params.get("text", "")
            results = await manager.recall(
                query,
                session_id=params.get("session_id"),
                limit=params.get("limit", 10),
            )
            formatted = [
                {
                    "source": r["source"],
                    "id": r["id"],
                    "content": r["content"][:200],
                    "score": round(r["score"], 3),
                    "created_at": r["created_at"],
                }
                for r in results
            ]
            return {"success": True, "results": formatted, "count": len(formatted)}
        elif action == "summary":
            return {"success": True, **await manager.get_memory_summary()}
        elif action == "cleanup":
            result = await manager.cleanup_old_data(days_threshold=params.get("days", 30))
            return {
                "success": True,
                "deleted_facts": result["deleted_facts"],
                "deleted_conversations": result["deleted_conversations"],
            }
        else:
            return {"error": f"Неизвестное действие memory/{action}"}

    elif category == "task":
        if action == "create":
            description = params.get("description") or params.get("text") or params.get("task", "")
            task_id = task_create(session_id, description, params.get("metadata"))
            return task_id
        elif action == "add_attempt":
            task_id = params.get("task_id") or params.get("id") or params.get("task", "")
            return task_add_attempt(
                task_id,
                params.get("actions_taken") or params.get("actions", []),
                params.get("result") or params.get("outcome"),
                params.get("success", True),
                params.get("error_message") or params.get("error"),
            )
        elif action == "add_insight":
            task_id = params.get("task_id") or params.get("id") or params.get("task", "")
            content = params.get("content") or params.get("text") or params.get("insight", "")
            return task_add_insight(
                task_id,
                content,
                params.get("insight_type", "learning"),
                params.get("importance", 5),
            )
        elif action == "update_status":
            task_id = params.get("task_id") or params.get("id") or params.get("task", "")
            status = params.get("status") or params.get("state", "")
            return task_update_status(task_id, status)
        elif action == "get_context":
            task_id = params.get("task_id") or params.get("id") or params.get("task", "")
            return task_get_context(task_id)
        elif action == "resume":
            task_id = params.get("task_id") or params.get("id") or params.get("task")
            return task_resume(task_id)
        elif action == "list_incomplete":
            return task_list_incomplete(session_id)
        elif action == "search_similar":
            description = params.get("description") or params.get("query") or params.get("text", "")
            return task_search_similar(description, params.get("limit", 5))
        else:
            return {"error": f"Неизвестное действие task/{action}"}

    elif category == "result":
        manager = get_results_manager()
        if action == "save":
            content = params.get("content") or params.get("data") or params.get("text", "")
            try:
                content = json.loads(content) if isinstance(content, str) else content
            except Exception:
                pass
            return result_save(
                session_id=session_id,
                result_type=params.get("result_type") or params.get("type") or "general",
                content=content,
                title=params.get("title"),
                task_id=params.get("task_id"),
                ttl_hours=params.get("ttl_hours", 24),
            )
        elif action == "get":
            result_id = params.get("result_id") or params.get("id", "")
            return result_get(result_id)
        elif action == "list":
            return result_list(session_id, params.get("result_type"), params.get("limit", 10))
        elif action == "get_latest":
            return result_get_latest(session_id, params.get("result_type"))
        else:
            return {"error": f"Неизвестное действие result/{action}"}

    elif category == "skill":
        if action == "get_info":
            skill_name = params.get("skill_name") or params.get("name")
            skill = skill_loader.load_full(skill_name)
            if skill:
                return {
                    "success": True,
                    "name": skill.name,
                    "description": skill.description,
                    "content": skill.content,
                    "triggers": skill.triggers,
                }
            return {"success": False, "error": f"Навык '{skill_name}' не найден"}
        elif action == "run_script":
            skill_name = params.get("skill_name") or params.get("name")
            script_name = (
                params.get("script_name") or params.get("script") or params.get("name", "")
            )
            return run_skill_script(
                skill_loader,
                skill_name,
                script_name,
                params.get("args", []),
                params.get("timeout", 60),
            )
        else:
            return {"error": f"Неизвестное действие skill/{action}"}

    else:
        return {
            "error": f"Неизвестная категория: {category}. Доступные: {', '.join(list_categories())}"
        }


async def _run_category_action(
    category: str,
    action: str,
    params: dict[str, Any],
    session_id: str,
    task_id: int | None = None,
) -> dict[str, Any]:
    """Единый путь для tool_use и слэш-алиасов: маршрутизация + автосохранение (T006).

    task_id — задача текущего цикла: при resume в новой сессии открытой задачи
    у сессии нет, и результаты обязаны привязаться к возобновлённой (I4).
    """
    if category == "result" and action == "save" and not params.get("task_id"):
        params["task_id"] = task_id or get_task_lifecycle().get_open_task_id(session_id)
    result = await dispatch_tool_use(category, action, params, session_id)
    try:
        get_task_lifecycle().autosave_tool_result(
            session_id, category, action, params, result, task_id=task_id
        )
    except Exception:
        log.exception(
            "Автосохранение результата %s/%s не удалось (session_id=%s)",
            category,
            action,
            session_id,
        )
    return result


async def execute_tool(
    name: str, arguments: dict[str, Any], session_id: str = "", task_id: int | None = None
) -> dict[str, Any]:
    """Выполняет вызванный инструмент (прямое имя, tool_use или слэш-алиас)."""
    if name == "run_shell":
        return run_shell(arguments["command"], arguments.get("timeout", 60))
    elif name == "read_file":
        return read_file(arguments["path"], arguments.get("offset", 0), arguments.get("limit", 100))
    elif name == "write_file":
        return write_file(arguments["path"], arguments["content"], arguments.get("append", False))
    elif name == "list_dir":
        return list_dir(arguments.get("path", "."))
    elif name == "tool_get_available":
        category = arguments["category"]
        info = get_category_tools(category)
        if not info:
            return {
                "error": f"Категория '{category}' не найдена. Доступные: {', '.join(list_categories())}"
            }
        actions_desc = {}
        for act_name, act_info in info["actions"].items():
            actions_desc[act_name] = act_info["description"]
        return {
            "success": True,
            "category": category,
            "description": info["description"],
            "actions": actions_desc,
        }
    elif name == "tool_use":
        category = arguments["category"]
        action = arguments["action"]
        params = dict(arguments.get("params") or {})
        return await _run_category_action(category, action, params, session_id, task_id)
    else:
        alias = resolve_alias(name)
        if alias is not None:
            category, action = alias
            return await _run_category_action(
                category, action, dict(arguments or {}), session_id, task_id
            )
        return unknown_tool_error(name)


# Кэш для system prompt (для локальных LLM)
_cached_system_prompt = None
_cached_memory_hash = None


async def agent_loop(
    user_message: str,
    session_id: str,
    resume_task_id: int | None = None,
    resume_messages: list[dict[str, Any]] | None = None,
) -> str | dict[str, Any]:
    """
    Основной цикл агента:
    1. Отправляет сообщение LLM с доступными инструментами
    2. Получает ответ (текст или tool_call)
    3. Выполняет инструмент
    4. Отправляет результат обратно в LLM
    5. Повторяет до MAX_ITERATIONS или финального ответа

    resume_task_id / resume_messages — продолжение с последнего чекпоинта, а не с чистого листа (I6).

    Возвращает финальный ответ (str) либо структурированный статус при исчерпании
    лимита итераций/бюджета LLM (T007, п.5): {"status", "message", "checkpoint_id", "task_id"}.
    """
    global _cached_system_prompt, _cached_memory_hash

    lifecycle = get_task_lifecycle()

    resume_context: dict[str, Any] | None = None
    if resume_task_id is not None:
        resume_context = build_resume_context(resume_task_id, db_path=lifecycle.db_path)
        task_id = resume_task_id
        lifecycle.tracker.update_task_status(task_id, "in_progress")
    else:
        task_id = lifecycle.ensure_task(session_id, user_message)

    if resume_messages is not None:
        restored_messages = [dict(message) for message in resume_messages]
    elif resume_context is not None and resume_context["messages"]:
        restored_messages = [dict(message) for message in resume_context["messages"]]
    else:
        restored_messages = []

    memory = get_memory_manager()
    await memory.add_conversation(session_id, "user", user_message)

    if restored_messages:
        # Контекст восстановлен из чекпоинта: system+прошлая работа уже в сообщениях
        messages: list[dict[str, Any]] = restored_messages + [
            {"role": "user", "content": user_message}
        ]
    else:
        memory_context = await memory.build_context_prompt(user_message, session_id)
        results_manager = get_results_manager()
        results_context = results_manager.build_results_context(session_id, limit=5)

        # Кэширование system prompt для локальных LLM (ollama, lmstudio, localai)
        # Это экономит время на повторную генерацию одинакового промпта
        if LLM_PROVIDER.lower() in ["ollama", "lmstudio", "localai", "vllm", "textgen"]:
            context_hash = hash((memory_context or "", results_context or ""))
            if _cached_system_prompt and _cached_memory_hash == context_hash:
                system_prompt_with_memory = _cached_system_prompt
            else:
                system_prompt_with_memory = SYSTEM_PROMPT
                if memory_context:
                    system_prompt_with_memory += f"\n\n{memory_context}"
                if results_context:
                    system_prompt_with_memory += f"\n\n{results_context}"
                _cached_system_prompt = system_prompt_with_memory
                _cached_memory_hash = context_hash
        else:
            # Для облачных провайдеров (OpenAI, OpenRouter) не кэшируем - они сами кэшируют
            system_prompt_with_memory = SYSTEM_PROMPT
            if memory_context:
                system_prompt_with_memory += f"\n\n{memory_context}"
            if results_context:
                system_prompt_with_memory += f"\n\n{results_context}"

        messages = [
            {"role": "system", "content": system_prompt_with_memory},
            {"role": "user", "content": user_message},
        ]

    actions_taken: list[str] = []
    current_iteration = 0

    def _save_checkpoint(status: str, iteration: int) -> int | None:
        """Best-effort чекпоинт: ошибка записи логируется, но не роняет цикл (I2)."""
        try:
            return get_checkpoint_manager().save_checkpoint(
                session_id, messages, task_id=task_id, iteration=iteration, status=status
            )
        except Exception:
            log.exception(
                "Не удалось сохранить чекпоинт (session_id=%s, status=%s)", session_id, status
            )
            return None

    def _finalize(
        actions_taken: list[str],
        result: str,
        *,
        success: bool,
        error_message: str | None = None,
        final_status: str,
    ) -> None:
        """Best-effort фиксация попытки и статуса задачи (I3)."""
        try:
            lifecycle.finalize_attempt(
                task_id,
                actions_taken,
                result,
                success=success,
                error_message=error_message,
                final_status=final_status,
            )
        except Exception:
            log.exception(
                "Не удалось зафиксировать попытку (task_id=%s, final_status=%s)",
                task_id,
                final_status,
            )

    async def _limit_exit(message: str, iteration: int) -> dict[str, Any]:
        """Выход по лимиту (итерации/бюджет): чекпоинт limit_hit, попытка и честный отчёт (I2, I7)."""
        checkpoint_id = _save_checkpoint("limit_hit", iteration)
        try:
            # Текст сообщения не теряется — остаётся в conversations (T007, п.5)
            await memory.add_conversation(session_id, "assistant", message)
        except Exception:
            log.exception("Не удалось сохранить сообщение о лимите (session_id=%s)", session_id)
        _finalize(actions_taken, message, success=False, final_status="in_progress")
        return {
            "status": "limit_hit",
            "message": message,
            "checkpoint_id": checkpoint_id,
            "task_id": task_id,
        }

    try:
        for current_iteration in range(MAX_ITERATIONS):
            console.print_iteration(current_iteration + 1, MAX_ITERATIONS)

            try:
                # Каждый запрос к LLM учитывается в бюджете сессии (I7)
                get_request_budget().charge()
                response = await llm_provider.create_completion(
                    messages=messages,
                    tools=TOOLS if provider_config["supports_functions"] else None,
                    tool_choice="auto",
                )
            except LLMBudgetExceeded as e:
                if e.error_type != "budget":
                    raise
                return await _limit_exit(
                    "Исчерпан бюджет LLM-запросов. Задача не завершена.", current_iteration
                )

            # Логирование использования токенов
            if hasattr(response, "usage") and response.usage:
                console.print_tokens(
                    response.usage.prompt_tokens,
                    response.usage.completion_tokens,
                    response.usage.total_tokens,
                )

            message = response.choices[0].message

            if not message.tool_calls:
                final_response = message.content or "Готово."
                messages.append({"role": "assistant", "content": final_response})
                await memory.add_conversation(session_id, "assistant", final_response)
                _save_checkpoint("completed", current_iteration + 1)
                _finalize(actions_taken, final_response, success=True, final_status="completed")
                return final_response

            messages.append(
                {
                    "role": "assistant",
                    "content": message.content or "",
                    "tool_calls": [
                        {
                            "id": tc.id,
                            "type": "function",
                            "function": {
                                "name": tc.function.name,
                                "arguments": tc.function.arguments,
                            },
                        }
                        for tc in message.tool_calls
                    ],
                }
            )

            for tool_call in message.tool_calls:
                name = tool_call.function.name
                try:
                    args = parse_tool_arguments(tool_call.function.arguments)
                except ToolArgsError as e:
                    # Обрезанный/битый JSON не роняет цикл (T009): отвечаем модели structured error
                    log.warning(
                        "Некорректные аргументы tool-call %s (reason=%s, char_pos=%s): %s",
                        name,
                        e.reason,
                        e.char_pos,
                        e,
                    )
                    result = e.as_tool_result()
                    result_str = json.dumps(result, ensure_ascii=False, default=str)
                    console.print_tool_call(name, {"_raw_arguments": e.raw_preview})
                    console.print_tool_result(result)
                    actions_taken.append(f"{name}(invalid_args:{e.reason})")
                    messages.append(
                        {"role": "tool", "tool_call_id": tool_call.id, "content": result_str}
                    )
                    continue

                console.print_tool_call(name, args)

                result = await execute_tool(name, args, session_id, task_id=task_id)
                result_str = json.dumps(result, ensure_ascii=False, default=str)
                if name == "tool_use":
                    actions_taken.append(f"tool_use({args.get('category')}/{args.get('action')})")
                else:
                    actions_taken.append(name)

                console.print_tool_result(result)

                messages.append(
                    {"role": "tool", "tool_call_id": tool_call.id, "content": result_str}
                )

            _save_checkpoint("in_progress", current_iteration + 1)

        return await _limit_exit("Достигнут лимит итераций. Задача не завершена.", MAX_ITERATIONS)
    except Exception as e:
        _save_checkpoint("error", current_iteration + 1)
        _finalize(
            actions_taken,
            f"Ошибка: {e}",
            success=False,
            error_message=str(e),
            final_status="failed",
        )
        raise


async def main(argv: list[str] | None = None) -> None:
    args = parse_args(argv)
    interactive = _is_interactive() and not args.no_interactive

    resume_task_id = await _resolve_resume_task(args.resume, interactive)
    session_id = str(uuid.uuid4())
    if resume_task_id is not None:
        try:
            context = build_resume_context(resume_task_id)
            session_id = context["task"]["session_id"]
        except ValueError as e:
            console.print_error(str(e))
            resume_task_id = None

    console.print_session(session_id)

    while True:
        try:
            text = await user_input.get_input()
            if not text:
                continue
            if text.lower() in ["exit", "quit", "выход"]:
                break

            console.print_thinking()
            result = await agent_loop(text, session_id, resume_task_id=resume_task_id)
            resume_task_id = None
            console.print_thinking_done()
            # Структурированный статус (лимиты) показываем как сообщение (T007, п.5)
            message = result["message"] if isinstance(result, dict) else result
            console.print_agent_response(message)

        except KeyboardInterrupt:
            console.print_goodbye()
            break
        except Exception as e:
            console.print_thinking_done()
            console.print_error(str(e))

    await browser_close()


if __name__ == "__main__":
    asyncio.run(main())
