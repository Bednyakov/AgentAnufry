"""
Rich-based beautiful terminal output for the agent.

Disable with: AGENT_RICH=0 or console.disable()
"""

import os
import json
from typing import Any, Optional

from rich.console import Console as RichConsole
from rich.markdown import Markdown
from rich.panel import Panel
from rich.syntax import Syntax
from rich.table import Table
from rich.text import Text
from rich.theme import Theme
from rich import box


AGENT_THEME = Theme({
    "info": "cyan",
    "success": "green",
    "warning": "yellow",
    "error": "bold red",
    "user": "bold blue",
    "agent": "bold green",
    "tool": "bold magenta",
    "dim": "dim white",
})


class AgentConsole:
    """
    Обёртка над Rich Console с лёгким отключением.

    Все методы безопасны — при выключенном режиме работают как plain print.
    """

    def __init__(self, enabled: Optional[bool] = None):
        if enabled is None:
            enabled = os.getenv("AGENT_RICH", "1") != "0"
        self._enabled = enabled
        if self._enabled:
            self._rc = RichConsole(theme=AGENT_THEME, highlight=False)
        else:
            self._rc = None

    # ---------- toggle ----------

    def enable(self):
        self._enabled = True
        self._rc = RichConsole(theme=AGENT_THEME, highlight=False)

    def disable(self):
        self._enabled = False
        self._rc = None

    @property
    def is_enabled(self) -> bool:
        return self._enabled

    # ---------- low-level ----------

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

    # ---------- styled blocks ----------

    def print_welcome(self, provider: str, base_url: str, model: str,
                      supports_functions: bool, registry_version: str,
                      core_tools: int, extended_actions: int):
        if not self._enabled:
            print(f"Провайдер: {provider} | Модель: {model}")
            return

        table = Table(box=box.ROUNDED, show_header=False, padding=(0, 1))
        table.add_column(style="bold")
        table.add_column()
        table.add_row("Провайдер", provider)
        table.add_row("URL", base_url)
        table.add_row("Модель", model)
        table.add_row("Function Calling", "[success]✓[/]" if supports_functions else "[error]✗[/]")
        table.add_row("Реестр", f"v{registry_version} ({core_tools} core + {extended_actions} extended)")

        self._rc.print(Panel(table, title="[bold]Агент Ануфрий[/]", border_style="cyan"))

    def print_session(self, session_id: str):
        if self._enabled:
            self._rc.print(f"📝 Сессия: [dim]{session_id[:8]}...[/]")
        else:
            print(f"Сессия: {session_id[:8]}...")

    def print_iteration(self, iteration: int, total: int):
        if self._enabled:
            self._rc.print(f"[dim]── итерация {iteration}/{total} ──[/]")
        else:
            print(f"--- итерация {iteration}/{total} ---")

    def print_tokens(self, prompt_tokens: int, completion_tokens: int, total_tokens: int):
        if self._enabled:
            self._rc.print(
                f"[dim]📊 tokens: {prompt_tokens} prompt + {completion_tokens} completion = {total_tokens}[/]"
            )
        else:
            print(f"Токены: {prompt_tokens}+{completion_tokens}={total_tokens}")

    def print_tool_call(self, name: str, args: dict):
        if self._enabled:
            args_str = json.dumps(args, ensure_ascii=False)
            self._rc.print(
                Panel(
                    Syntax(args_str, "json", theme="monokai", line_numbers=False),
                    title=f"[tool]🔧 {name}[/]",
                    border_style="magenta",
                    padding=(0, 1),
                )
            )
        else:
            print(f"🔧 {name}({json.dumps(args, ensure_ascii=False)})")

    def print_tool_result(self, result: Any, max_len: int = 500):
        result_str = json.dumps(result, ensure_ascii=False, default=str)
        truncated = result_str[:max_len] + ("..." if len(result_str) > max_len else "")

        if self._enabled:
            self._rc.print(
                Panel(
                    truncated,
                    title="[dim]📤 результат[/]",
                    border_style="dim",
                    padding=(0, 1),
                )
            )
        else:
            print(f"📤 {truncated}")

    def print_agent_response(self, text: str):
        if self._enabled:
            self._rc.print()
            self._rc.print(Panel(Markdown(text), title="[agent]🤖 Ответ[/]", border_style="green"))
        else:
            print(f"\n🤖 {text}")

    def print_thinking(self):
        if self._enabled:
            self._rc.print("[dim]⏳ Думаю...[/]")
        else:
            print("⏳ Думаю...")

    def print_error(self, message: str):
        if self._enabled:
            self._rc.print(f"[error]❌ {message}[/]")
        else:
            print(f"❌ {message}")

    def print_goodbye(self):
        if self._enabled:
            self._rc.print("[dim]👋 До свидания![/]")
        else:
            print("👋 До свидания!")

    # ---------- generic markdown ----------

    def print_markdown(self, text: str):
        if self._enabled:
            self._rc.print(Markdown(text))
        else:
            print(text)

    def print_code(self, code: str, language: str = "python"):
        if self._enabled:
            self._rc.print(Syntax(code, language, theme="monokai"))
        else:
            print(code)
