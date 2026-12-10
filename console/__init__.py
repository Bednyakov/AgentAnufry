"""
Красивая консольная оболочка агента на базе Rich + Prompt Toolkit.

Отключается переменной окружения AGENT_RICH=0 или вызовом console.disable().
Тема: AGENT_THEME=auto|8color|truecolor|high-contrast
"""

from console.display import AgentConsole
from console.input_handler import AgentInput

__all__ = ["AgentConsole", "AgentInput", "get_console", "get_input"]

_console_instance = None
_input_instance = None


def get_console(**kwargs) -> AgentConsole:
    """Возвращает синглтон консоли."""
    global _console_instance
    if _console_instance is None:
        _console_instance = AgentConsole(**kwargs)
    return _console_instance


def get_input(**kwargs) -> AgentInput:
    """Возвращает синглтон ввода."""
    global _input_instance
    if _input_instance is None:
        _input_instance = AgentInput(**kwargs)
    return _input_instance
