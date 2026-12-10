"""
Красивый терминальный вывод для агента на базе Rich.

Отключение: AGENT_RICH=0 или console.disable()
Управление темой: AGENT_THEME=auto|8color|truecolor|high-contrast
Включение alt-screen TUI: AGENT_TUI=1
Включение Live-рендеринга: AGENT_LIVE=1
"""

import os
import sys
import json
import time
from typing import Any, Optional, List
from dataclasses import dataclass

from rich.console import Console as RichConsole, Group
from rich.markdown import Markdown
from rich.panel import Panel
from rich.syntax import Syntax
from rich.table import Table
from rich.text import Text
from rich import box
from rich.live import Live
from rich.layout import Layout

from console.theme import (
    BOX_STYLES,
    get_theme,
)


@dataclass
class ConversationEntry:
    """Запись в логе диалога."""
    renderable: Any
    style: str = ""


class AgentConsole:
    """
    Обёртка над Rich Console с лёгким отключением.

    Все методы безопасны — при выключенном режиме работают как обычный print.
    Поддерживает Live + Layout для стабильного рендеринга без мерцания.
    """

    def __init__(self, enabled: Optional[bool] = None, theme: Optional[str] = None):
        if enabled is None:
            enabled = os.getenv("AGENT_RICH", "1") != "0"
        self._enabled = enabled
        
        # AGENT_TUI=1 — включить alt-screen режим (полноэкранный TUI)
        self._use_alt_screen = os.getenv("AGENT_TUI", "0") == "1"
        
        # AGENT_LIVE=1 — включить Live рендеринг (по умолчанию выкл для совместимости)
        self._force_live = os.getenv("AGENT_LIVE", "0") == "1"
        
        # Определение TTY для Live рендеринга
        # Live генерирует ANSI escape-коды, которые выглядят как мусор в не-TTY окружении
        self._is_tty = sys.stdout.isatty() if hasattr(sys.stdout, 'isatty') else False
        
        # Дополнительная проверка: TERM должен поддерживать ANSI (не "dumb", не пустой)
        term = os.getenv("TERM", "").lower()
        self._term_supports_ansi = self._is_tty and term not in ("", "dumb", "unknown")
        
        # Загрузка темы (из параметра, env или автоопределение)
        if theme is None:
            theme = os.getenv("AGENT_THEME", "auto")
        self._theme = get_theme(theme)
        
        if self._enabled:
            self._rc = RichConsole(theme=self._theme, highlight=False)
            self._conversation_log: List[ConversationEntry] = []
            self._thinking_active = False
            self._live_started = False
            self._layout = self._build_layout()
            # Создаём Live только если: явно включено через AGENT_LIVE=1, 
            # терминал поддерживает ANSI, или AGENT_TUI=1
            # AGENT_LIVE=1 переопределяет проверку TTY (пользователь знает свой терминал)
            self._use_live = self._force_live or self._term_supports_ansi or self._use_alt_screen
            if self._use_live:
                self._live = Live(
                    self._layout,
                    console=self._rc,
                    refresh_per_second=12,
                    screen=self._use_alt_screen,
                    transient=False,  # Сохранить вывод при выходе
                )
            else:
                self._live = None
        else:
            self._rc = None
            self._layout = None
            self._live = None
            self._conversation_log = []
            self._thinking_active = False
            self._live_started = False
            self._use_live = False

    # ---------- построение layout ----------

    def _build_layout(self) -> Layout:
        """Построить основной layout с conversation_log и status_bar."""
        layout = Layout(name="root")
        
        layout.split(
            Layout(name="conversation_log", ratio=1),
            Layout(name="status_bar", size=1),
        )
        
        # Инициализация пустым контентом
        layout["conversation_log"].update(self._render_conversation_log())
        layout["status_bar"].update(self._render_status_bar())
        
        return layout

    def _render_conversation_log(self) -> Group:
        """Отрендерить все записи диалога как Group."""
        if not self._conversation_log:
            return Group(Text("Начните диалог...", style="dim"))
        
        renderables = []
        for entry in self._conversation_log:
            renderables.append(entry.renderable)
        return Group(*renderables)

    def _render_status_bar(self) -> Text:
        """Отрендерить status bar (спиннер мышления или пусто)."""
        if self._thinking_active:
            return Text.assemble(
                ("⠋ ", "bold green"),
                ("Думаю...", "dim")
            )
        return Text("")

    # Removed _render_header and _render_input — ввод обрабатывается prompt_toolkit отдельно

    # ---------- управление Live ----------

    def start_live(self):
        """Запустить контекстный менеджер Live."""
        if self._enabled and self._use_live and self._live and not self._live_started:
            self._live.start()
            self._live_started = True

    def stop_live(self):
        """Остановить контекстный менеджер Live."""
        if self._enabled and self._use_live and self._live and self._live_started:
            self._live.stop()
            self._live_started = False

    def _update_layout(self):
        """Обновить все регионы layout."""
        if not self._enabled or not self._layout:
            return
        self._layout["conversation_log"].update(self._render_conversation_log())
        self._layout["status_bar"].update(self._render_status_bar())
        if self._live_started:
            self._live.refresh()

    # ---------- включение/выключение ----------

    def enable(self, theme: Optional[str] = None):
        self._enabled = True
        if theme is None:
            theme = os.getenv("AGENT_THEME", "auto")
        self._theme = get_theme(theme)
        self._use_alt_screen = os.getenv("AGENT_TUI", "0") == "1"
        self._force_live = os.getenv("AGENT_LIVE", "0") == "1"
        self._is_tty = sys.stdout.isatty() if hasattr(sys.stdout, 'isatty') else False
        term = os.getenv("TERM", "").lower()
        self._term_supports_ansi = self._is_tty and term not in ("", "dumb", "unknown")
        self._use_live = self._force_live or self._term_supports_ansi or self._use_alt_screen
        self._rc = RichConsole(theme=self._theme, highlight=False)
        self._layout = self._build_layout()
        if self._use_live:
            self._live = Live(
                self._layout,
                console=self._rc,
                refresh_per_second=12,
                screen=self._use_alt_screen,
                transient=False,
            )
        else:
            self._live = None
        self._conversation_log = []
        self._thinking_active = False
        self._live_started = False

    def disable(self):
        if self._live_started:
            self.stop_live()
        self._enabled = False
        self._rc = None
        self._layout = None
        self._live = None

    @property
    def is_enabled(self) -> bool:
        return self._enabled

    # ---------- низкоуровневый вывод ----------

    def _print(self, *args, **kwargs):
        """Обычный print через Rich или builtin."""
        if self._enabled and self._rc:
            self._rc.print(*args, **kwargs)
        else:
            print(*args)

    def print(self, text: str, style: str = ""):
        if self._enabled and self._rc:
            self._rc.print(text, style=style)
        else:
            print(text)

    # ---------- буферизация лога диалога ----------

    def _add_to_log(self, renderable: Any, style: str = ""):
        """Добавить renderable в лог диалога и обновить."""
        self._conversation_log.append(ConversationEntry(renderable, style))
        if self._live_started:
            self._update_layout()
        else:
            # Fallback: прямой вывод когда Live не запущен
            if self._enabled and self._rc:
                self._rc.print(renderable)
            elif not self._enabled:
                # Plain text fallback для не-Rich режима
                if hasattr(renderable, '__str__'):
                    print(str(renderable))

    def _clear_log(self):
        """Очистить лог диалога."""
        self._conversation_log.clear()
        if self._live_started:
            self._update_layout()

    # ---------- хелпер: создание панели со стандартным стилем ----------

    def _make_panel(
        self,
        content,
        title: str,
        style_key: str,
        padding: tuple = (0, 1),
        expand: bool = False,
    ) -> Panel:
        """Создать панель со стандартизированным стилем границы."""
        if not self._enabled:
            return None
        
        box_name, border_style = BOX_STYLES[style_key]
        box_style = getattr(box, box_name)
        
        return Panel(
            content,
            title=title,
            border_style=border_style,
            box=box_style,
            padding=padding,
            expand=expand,
        )

    # ---------- стилизованные блоки вывода ----------

    def print_welcome(self, provider: str, base_url: str, model: str,
                      supports_functions: bool, registry_version: str,
                      core_tools: int, extended_actions: int):
        if not self._enabled:
            print(f"Провайдер: {provider} | Модель: {model}")
            return

        table = Table(box=box.MINIMAL, show_header=False, padding=(0, 1))
        table.add_column(style="bold")
        table.add_column()
        table.add_row("Провайдер", provider)
        table.add_row("URL", base_url)
        table.add_row("Модель", model)
        table.add_row("Function Calling", "[success]✓[/]" if supports_functions else "[error]✗[/]")
        table.add_row("Реестр", f"v{registry_version} ({core_tools} core + {extended_actions} extended)")

        panel = self._make_panel(
            table,
            title="Агент Ануфрий",
            style_key="system",
            padding=(0, 1),
        )
        self._add_to_log(panel)

    def print_session(self, session_id: str):
        if self._enabled:
            self._add_to_log(Text(f"Сессия: {session_id[:8]}...", style="dim"))
        else:
            print(f"Сессия: {session_id[:8]}...")

    def print_iteration(self, iteration: int, total: int):
        if self._enabled:
            self._add_to_log(Text(f"── итерация {iteration}/{total} ──", style="dim"))
        else:
            print(f"--- итерация {iteration}/{total} ---")

    def print_tokens(self, prompt_tokens: int, completion_tokens: int, total_tokens: int):
        if self._enabled:
            self._add_to_log(
                Text(f"Tokens: {prompt_tokens} prompt + {completion_tokens} completion = {total_tokens}", style="dim")
            )
        else:
            print(f"Токены: {prompt_tokens}+{completion_tokens}={total_tokens}")

    def print_user_message(self, text: str):
        """Вывести сообщение пользователя с минимальной синей границей."""
        if not self._enabled:
            print(f"Вы: {text}")
            return
        
        panel = self._make_panel(
            text,
            title="Вы",
            style_key="user",
            padding=(0, 1),
        )
        self._add_to_log(panel)

    def print_tool_call(self, name: str, args: dict):
        if self._enabled:
            args_str = json.dumps(args, ensure_ascii=False, indent=2)
            panel = self._make_panel(
                Syntax(args_str, "json", theme="monokai", line_numbers=False, word_wrap=True),
                title=name,
                style_key="tool",
                padding=(0, 1),
            )
            self._add_to_log(panel)
        else:
            print(f"🔧 {name}({json.dumps(args, ensure_ascii=False)})")

    def print_tool_result(self, result: Any, max_len: int = 500):
        result_str = json.dumps(result, ensure_ascii=False, default=str)
        truncated = result_str[:max_len] + ("…" if len(result_str) > max_len else "")

        if self._enabled:
            panel = self._make_panel(
                truncated,
                title="Результат",
                style_key="result",
                padding=(0, 1),
            )
            self._add_to_log(panel)
        else:
            print(f"📤 {truncated}")

    def print_agent_response(self, text: str):
        if self._enabled:
            panel = self._make_panel(
                Markdown(text),
                title="Агент",
                style_key="agent",
                padding=(1, 1),  # чуть больше вертикального padding для читаемости
            )
            self._add_to_log(panel)
        else:
            print(f"\n{text}")

    def print_thinking(self):
        """Активировать спиннер мышления в status bar."""
        if self._enabled:
            self._thinking_active = True
            self._update_layout()
        else:
            print("⏳ Думаю...")

    def print_thinking_done(self):
        """Деактивировать спиннер мышления."""
        if self._enabled:
            self._thinking_active = False
            self._update_layout()

    def print_error(self, message: str):
        if self._enabled:
            panel = self._make_panel(
                message,
                title="Ошибка",
                style_key="error",
                padding=(0, 1),
            )
            self._add_to_log(panel)
        else:
            print(f"❌ {message}")

    def print_system(self, message: str):
        """Вывести системное сообщение с минимальной cyan границей."""
        if self._enabled:
            panel = self._make_panel(
                message,
                title="Система",
                style_key="system",
                padding=(0, 1),
            )
            self._add_to_log(panel)
        else:
            print(f"[System] {message}")

    def print_goodbye(self):
        if self._enabled:
            self._add_to_log(Text("До свидания!", style="dim"))
            # Дать время увидеть сообщение перед остановкой Live
            time.sleep(0.3)
        else:
            print("До свидания!")

    # ---------- общий markdown ----------

    def print_markdown(self, text: str):
        if self._enabled:
            self._add_to_log(Markdown(text))
        else:
            print(text)

    def print_code(self, code: str, language: str = "python"):
        if self._enabled:
            self._add_to_log(Syntax(code, language, theme="monokai"))
        else:
            print(code)