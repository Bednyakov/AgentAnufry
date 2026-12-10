"""
Ввод на базе Prompt Toolkit для агента.

Предоставляет историю, поддержку многострочного ввода
и graceful fallback к встроенному input().
"""

import os
import asyncio
from typing import Optional

from prompt_toolkit import PromptSession
from prompt_toolkit.history import FileHistory
from prompt_toolkit.styles import Style
from prompt_toolkit.formatted_text import HTML
from prompt_toolkit.patch_stdout import patch_stdout
from prompt_toolkit.key_binding import KeyBindings


PROMPT_STYLE = Style.from_dict({
    "prompt": "bold ansiblue",
})

DEFAULT_PROMPT_MESSAGE = HTML('<ansiblue>Вы: </ansiblue>')


class AgentInput:
    """
    Обёртка над PromptSession с лёгким отключением.

    При отключении используется обычный input().
    """

    def __init__(self, enabled: Optional[bool] = None, history_path: str = "~/.agent_history"):
        if enabled is None:
            enabled = os.getenv("AGENT_RICH", "1") != "0"
        self._enabled = enabled
        self._history_path = os.path.expanduser(history_path)
        self._kb = self._build_keybindings()

        if self._enabled:
            history = FileHistory(self._history_path)
            self._session = PromptSession(
                history=history,
                style=PROMPT_STYLE,
                key_bindings=self._kb,
                enable_open_in_editor=True,
                multiline=False,  # Однострочный по умолчанию
                complete_while_typing=True,
            )
        else:
            self._session = None

    def _build_keybindings(self) -> KeyBindings:
        """Построить клавиатурные привязки для продвинутых пользователей."""
        kb = KeyBindings()

        @kb.add("c-space")  # Принять автодополнение
        def _(event):
            event.current_buffer.accept_suggestion()

        @kb.add("escape", "enter")  # Alt+Enter = новая строка (многострочный режим)
        def _(event):
            event.current_buffer.insert_text("\n")

        @kb.add("c-r")  # Ctrl+R = обратный поиск по истории
        def _(event):
            event.current_buffer.start_history_search()

        return kb

    def enable(self):
        self._enabled = True
        history = FileHistory(self._history_path)
        self._session = PromptSession(
            history=history,
            style=PROMPT_STYLE,
            key_bindings=self._kb,
            enable_open_in_editor=True,
            multiline=False,
            complete_while_typing=True,
        )

    def disable(self):
        self._enabled = False
        self._session = None

    def _blocking_prompt(self) -> str:
        """Блокирующий ввод — вызывается из executor."""
        try:
            return self._session.prompt(DEFAULT_PROMPT_MESSAGE).strip()
        except EOFError:
            return ""

    def _blocking_input(self) -> str:
        """Блокирующий input() — вызывается из executor."""
        try:
            return input("\nВы: ").strip()
        except EOFError:
            return ""

    async def get_input(self, message=DEFAULT_PROMPT_MESSAGE) -> str:
        """
        Считывает ввод пользователя.

        Запускает блокирующий ввод в executor, чтобы не блокировать event loop.
        Использует patch_stdout() для предотвращения конфликтов с Rich Live.
        """
        loop = asyncio.get_event_loop()
        if self._enabled and self._session:
            # patch_stdout предотвращает конфликты вывода с Rich Live
            with patch_stdout():
                return await loop.run_in_executor(None, lambda: self._session.prompt(message).strip())
        else:
            return await loop.run_in_executor(None, self._blocking_input)