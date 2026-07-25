"""
Prompt Toolkit-based input for the agent.

Provides history, multiline support, and graceful fallback to builtin input.
"""

import os
import asyncio
from typing import Optional

from prompt_toolkit import PromptSession
from prompt_toolkit.history import FileHistory
from prompt_toolkit.styles import Style
from prompt_toolkit.formatted_text import HTML


PROMPT_STYLE = Style.from_dict({
    "prompt": "bold ansiblue",
})

DEFAULT_PROMPT_MESSAGE = HTML('<ansigreen>💬 </ansigreen><ansiblue>Вы: </ansiblue>')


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

        if self._enabled:
            history = FileHistory(self._history_path)
            self._session = PromptSession(
                history=history,
                style=PROMPT_STYLE,
                enable_open_in_editor=True,
                multiline=False,
            )
        else:
            self._session = None

    def enable(self):
        self._enabled = True
        history = FileHistory(self._history_path)
        self._session = PromptSession(
            history=history,
            style=PROMPT_STYLE,
            enable_open_in_editor=True,
            multiline=False,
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
            return input("\n💬 Вы: ").strip()
        except EOFError:
            return ""

    async def get_input(self, message=DEFAULT_PROMPT_MESSAGE) -> str:
        """
        Считывает ввод пользователя.

        Запускает блокирующий ввод в executor, чтобы не блокировать event loop.
        """
        loop = asyncio.get_event_loop()
        if self._enabled and self._session:
            return await loop.run_in_executor(None, self._blocking_prompt)
        else:
            return await loop.run_in_executor(None, self._blocking_input)
