"""
Управление темами для консоли AgentAnufry.

Поддерживает: auto (автоопределение), 8color, truecolor, high-contrast
Управляется через переменную окружения AGENT_THEME.
"""

import os
from rich.theme import Theme
from rich.console import Console as RichConsole


# 8-цветная тема (обратная совместимость)
AGENT_THEME_8COLOR = Theme({
    "info": "cyan",
    "success": "green",
    "warning": "yellow",
    "error": "bold red",
    "user": "bold blue",
    "agent": "bold green",
    "tool": "bold magenta",
    "dim": "dim white",
    "system": "cyan",
    "border_user": "blue",
    "border_agent": "green",
    "border_tool": "magenta",
    "border_result": "dim",
    "border_error": "red",
    "border_system": "cyan",
})


# Truecolor тема (насыщенные RGB цвета)
AGENT_THEME_TRUECOLOR = Theme({
    "info": "#00d7ff",
    "success": "#5fff5f",
    "warning": "#ffaf00",
    "error": "#ff5f5f",
    "user": "#5fd7ff",
    "agent": "#5fff87",
    "tool": "#d787ff",
    "dim": "#808080",
    "system": "#00d7ff",
    "border_user": "#5fd7ff",
    "border_agent": "#5fff87",
    "border_tool": "#d787ff",
    "border_result": "#808080",
    "border_error": "#ff5f5f",
    "border_system": "#00d7ff",
    "bg": "#1e1e1e",
    "panel_bg": "#252525",
})


# High-contrast тема (доступность)
AGENT_THEME_HIGH_CONTRAST = Theme({
    "info": "bright_cyan",
    "success": "bright_green",
    "warning": "bright_yellow",
    "error": "bold bright_red",
    "user": "bold bright_blue",
    "agent": "bold bright_green",
    "tool": "bold bright_magenta",
    "dim": "bright_white",
    "system": "bright_cyan",
    "border_user": "bright_blue",
    "border_agent": "bright_green",
    "border_tool": "bright_magenta",
    "border_result": "bright_white",
    "border_error": "bright_red",
    "border_system": "bright_cyan",
})


THEMES = {
    "8color": AGENT_THEME_8COLOR,
    "truecolor": AGENT_THEME_TRUECOLOR,
    "high-contrast": AGENT_THEME_HIGH_CONTRAST,
}


def detect_color_system() -> str:
    """Определить цветовые возможности терминала."""
    # Создаём временную консоль для проверки color_system
    console = RichConsole()
    color_system = console.color_system
    
    if color_system is None:
        return "8color"  # Нет поддержки цветов
    elif color_system == "standard":
        return "8color"  # 16 цветов
    elif color_system == "256":
        return "8color"  # 256 цветов — используем 8color для совместимости
    elif color_system in ("truecolor", "windows"):
        return "truecolor"
    return "8color"


def get_theme(theme_name: str = "auto") -> Theme:
    """
    Получить тему по имени с автоопределением.
    
    Args:
        theme_name: "auto", "8color", "truecolor", "high-contrast"
    
    Returns:
        Экземпляр Rich Theme
    """
    if theme_name == "auto":
        theme_name = detect_color_system()
    
    return THEMES.get(theme_name, AGENT_THEME_8COLOR)


def get_theme_from_env() -> Theme:
    """Получить тему из переменной окружения AGENT_THEME."""
    theme_name = os.getenv("AGENT_THEME", "auto").lower()
    return get_theme(theme_name)


# Конфигурация стилей границ согласно DESIGN_SPEC_CONSOLE.md
BOX_STYLES = {
    "user":    ("MINIMAL", "border_user"),      # box.MINIMAL, синяя граница
    "agent":   ("ROUNDED", "border_agent"),    # box.ROUNDED, зелёная граница
    "tool":    ("ROUNDED", "border_tool"),     # box.ROUNDED, фиолетовая граница
    "result":  ("MINIMAL", "border_result"),   # box.MINIMAL, тусклая граница
    "error":   ("HEAVY",   "border_error"),    # box.HEAVY, красная граница
    "system":  ("MINIMAL", "border_system"),   # box.MINIMAL, cyan граница
}