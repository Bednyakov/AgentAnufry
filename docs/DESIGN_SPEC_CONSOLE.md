# Спецификация дизайна консоли AgentAnufry

**На основе реализации `console/display.py`, `console/input_handler.py`, `console/theme.py`**

---

## 1. Текущая архитектура

### Стек
- **Rich** (v13.9.4) — рендеринг, панели, таблицы, подсветка синтаксиса, markdown
- **Prompt Toolkit** (v3.0.48) — ввод, история, редактирование
- **Theme** — кастомные темы с семантическими именами цветов

### Точки входа
- `console.get_console()` → синглтон `AgentConsole`
- `console.get_input()` → синглтон `AgentInput`
- Оба уважают `AGENT_RICH=0` для plain-text fallback

---

## 2. Визуальные характеристики — реализованное состояние

### 2.1 Стили границ (Border Styles)

| Компонент | Box Style | Цвет границы | Заголовок |
|-----------|-----------|--------------|-----------|
| Welcome | `box.MINIMAL` | `cyan` | "Агент Ануфрий" |
| Пользователь | `box.MINIMAL` | `blue` | "Вы" |
| Tool call | `box.ROUNDED` | `magenta` | имя инструмента |
| Tool result | `box.MINIMAL` | `dim` | "Результат" |
| Agent response | `box.ROUNDED` | `green` | "Агент" |
| Error | `box.HEAVY` | `red` | "Ошибка" |
| System | `box.MINIMAL` | `cyan` | "Система" |

**Ключевое решение**: разные стили для разных типов сообщений — `MINIMAL` для частых/легких, `ROUNDED` для важных, `HEAVY` для ошибок.

### 2.2 Цветовые темы (AGENT_THEME)

Четыре варианта через переменную окружения:

```python
# 8-color (совместимость)
AGENT_THEME_8COLOR = Theme({
    "info": "cyan", "success": "green", "warning": "yellow",
    "error": "bold red", "user": "bold blue", "agent": "bold green",
    "tool": "bold magenta", "dim": "dim white", "system": "cyan",
    "border_user": "blue", "border_agent": "green", "border_tool": "magenta",
    "border_result": "dim", "border_error": "red", "border_system": "cyan",
})

# Truecolor (RGB)
AGENT_THEME_TRUECOLOR = Theme({
    "info": "#00d7ff", "success": "#5fff5f", "warning": "#ffaf00",
    "error": "#ff5f5f", "user": "#5fd7ff", "agent": "#5fff87",
    "tool": "#d787ff", "dim": "#808080", "system": "#00d7ff",
    "border_user": "#5fd7ff", "border_agent": "#5fff87", "border_tool": "#d787ff",
    "border_result": "#808080", "border_error": "#ff5f5f", "border_system": "#00d7ff",
    "bg": "#1e1e1e", "panel_bg": "#252525",
})

# High-contrast (доступность)
AGENT_THEME_HIGH_CONTRAST = Theme({
    "info": "bright_cyan", "success": "bright_green", "warning": "bright_yellow",
    "error": "bold bright_red", "user": "bold bright_blue", "agent": "bold bright_green",
    "tool": "bold bright_magenta", "dim": "bright_white", "system": "bright_cyan",
    "border_user": "bright_blue", "border_agent": "bright_green", "border_tool": "bright_magenta",
    "border_result": "bright_white", "border_error": "bright_red", "border_system": "bright_cyan",
})
```

Автоопределение: `AGENT_THEME=auto` → проверяет `console.color_system`.

### 2.3 Рендеринг сообщений

| Тип | Метод | Padding |
|-----|-------|---------|
| Welcome | Table в Panel (MINIMAL, cyan) | (0, 1) |
| User | Panel (MINIMAL, blue) | (0, 1) |
| Tool call | Panel с Syntax(JSON, monokai) (ROUNDED, magenta) | (0, 1) |
| Tool result | Panel (MINIMAL, dim), усечено до 500 символов | (0, 1) |
| Agent response | Markdown в Panel (ROUNDED, green) | (1, 1) |
| Error | Panel (HEAVY, red) | (0, 1) |
| System | Panel (MINIMAL, cyan) | (0, 1) |
| Thinking | In-place спиннер в status bar | — |

### 2.4 Ввод (Prompt/Input Area)

```python
PROMPT_STYLE = Style.from_dict({
    "prompt": "bold ansiblue",
})
DEFAULT_PROMPT_MESSAGE = HTML('<ansiblue>Вы: </ansiblue>')
```

- **Однострочный по умолчанию** (`multiline=False`)
- История: `~/.agent_history`
- `enable_open_in_editor=True` (Ctrl+X Ctrl+E → $EDITOR)
- **Alt+Enter** — добавить новую строку (многострочный режим)
- **Ctrl+R** — обратный поиск по истории
- **Ctrl+Space** — принять автодополнение
- Fallback: plain `input("\nВы: ")`

### 2.5 Типографика и отступы

- **Шрифты**: системные терминала
- **Markdown**: стандартный Rich (заголовки, код, списки)
- **Код**: подсветка `monokai`
- **Padding**: панели `(0, 1)` — без вертикального, 1 символ горизонтального
- **Agent response**: `(1, 1)` для читаемости

### 2.6 Стабильность / Anti-Flicker

**Реализовано (опционально через AGENT_LIVE=1):**
- `Live` + `Layout` — единый репейнт за кадр
- Буферизация диалога — `_conversation_log` список, рендер раз за итерацию
- In-place спиннер "⠋ Думаю..." в status bar
- `transient=False` — вывод остаётся после выхода

**По умолчанию ВЫКЛЮЧЕНО** (`AGENT_LIVE=0`) — чистый прямой вывод без ANSI-кодов обновления.

### 2.7 Анимации / Переходы

- Спиннер "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏" в status bar (12 FPS)
- Нет плавных переходов панелей — мгновенный рендер

---

## 3. Реализованные изменения vs. исходное состояние

| Аспект | Было | Стало |
|--------|------|-------|
| Layout | Линейный скролл | Буферизованный вывод + опциональный Live+Layout |
| Flicker | Высокий | Низкий (при AGENT_LIVE=1) |
| Thinking | Статическая строка | In-place спиннер (при AGENT_LIVE=1) |
| Границы | Все ROUNDED | MINIMAL/ROUNDED/HEAVY по типам |
| Темы | Только 8-color | 8color / truecolor / high-contrast / auto |
| Ввод | Однотипный | Alt+Enter для мультистрочного, Ctrl+R поиск |
| TUI | Нет | AGENT_TUI=1 — alt-screen режим |

---

## 4. Архитектура console/display.py

### 4.1 Основные классы

```python
class ConversationEntry:
    """Запись в логе диалога."""
    renderable: Any
    style: str = ""

class AgentConsole:
    """Обёртка над Rich Console с поддержкой Live+Layout."""
    
    def __init__(self, enabled=None, theme=None):
        # AGENT_RICH=0 — отключить Rich
        # AGENT_LIVE=1 — включить Live рендеринг
        # AGENT_TUI=1 — alt-screen режим
        # AGENT_THEME=auto|8color|truecolor|high-contrast
```

### 4.2 Live + Layout (при AGENT_LIVE=1)

```python
def _build_layout(self) -> Layout:
    layout = Layout(name="root")
    layout.split(
        Layout(name="conversation_log", ratio=1),
        Layout(name="status_bar", size=1),
    )
    return layout
```

Регионы:
- `conversation_log` — гибкий, растягивается
- `status_bar` — фиксированная 1 строка (спиннер/готово)

### 4.3 Буферизация вывода

```python
def _add_to_log(self, renderable: Any, style: str = ""):
    self._conversation_log.append(ConversationEntry(renderable, style))
    if self._live_started:
        self._update_layout()  # обновляет Layout раз за итерацию
    else:
        self._rc.print(renderable)  # прямой вывод если Live выкл
```

### 4.4 Стандартизированные панели

```python
def _make_panel(self, content, title, style_key, padding=(0, 1)):
    box_name, border_style = BOX_STYLES[style_key]
    box_style = getattr(box, box_name)
    return Panel(content, title=title, border_style=border_style, 
                 box=box_style, padding=padding)
```

`BOX_STYLES` из `theme.py`:
```python
BOX_STYLES = {
    "user":    ("MINIMAL", "border_user"),
    "agent":   ("ROUNDED", "border_agent"),
    "tool":    ("ROUNDED", "border_tool"),
    "result":  ("MINIMAL", "border_result"),
    "error":   ("HEAVY",   "border_error"),
    "system":  ("MINIMAL", "border_system"),
}
```

### 4.5 Методы вывода

- `print_welcome()` — таблица провайдера/модели в панели system
- `print_session(id)` — dim текст сессии
- `print_user_message(text)` — панель user (MINIMAL, blue)
- `print_tool_call(name, args)` — панель tool с Syntax(JSON)
- `print_tool_result(result)` — панель result (MINIMAL, dim)
- `print_agent_response(text)` — панель agent с Markdown
- `print_thinking()` / `print_thinking_done()` — спиннер в status bar
- `print_error(msg)` — панель error (HEAVY, red)
- `print_system(msg)` — панель system (MINIMAL, cyan)
- `print_tokens(...)` — dim текст в лог
- `print_iteration(i, total)` — dim разделитель
- `print_goodbye()` — dim прощание
- `start_live()` / `stop_live()` — управление Live контекстом

---

## 5. Архитектура console/theme.py

### 5.1 get_theme(theme_name)

```python
def get_theme(theme_name: str = "auto") -> Theme:
    if theme_name == "auto":
        theme_name = detect_color_system()
    return THEMES.get(theme_name, AGENT_THEME_8COLOR)
```

### 5.2 detect_color_system()

```python
def detect_color_system() -> str:
    console = RichConsole()
    cs = console.color_system
    if cs is None: return "8color"
    elif cs == "standard": return "8color"
    elif cs == "256": return "8color"
    elif cs in ("truecolor", "windows"): return "truecolor"
    return "8color"
```

---

## 6. Архитектура console/input_handler.py

### 6.1 Инициализация

```python
def __init__(self, enabled=None, history_path="~/.agent_history"):
    self._enabled = enabled or os.getenv("AGENT_RICH", "1") != "0"
    self._kb = self._build_keybindings()
    
    if self._enabled:
        self._session = PromptSession(
            history=FileHistory(history_path),
            style=PROMPT_STYLE,
            key_bindings=self._kb,
            enable_open_in_editor=True,
            multiline=False,  # однострочный по умолчанию
            complete_while_typing=True,
        )
```

### 6.2 Key Bindings

```python
def _build_keybindings(self) -> KeyBindings:
    kb = KeyBindings()
    
    @kb.add("c-space")  # Принять подсказку
    def _(event): event.current_buffer.accept_suggestion()
    
    @kb.add("escape", "enter")  # Alt+Enter = новая строка
    def _(event): event.current_buffer.insert_text("\n")
    
    @kb.add("c-r")  # Ctrl+R = поиск по истории
    def _(event): event.current_buffer.start_history_search()
    
    return kb
```

### 6.3 Асинхронный ввод с patch_stdout

```python
async def get_input(self, message=DEFAULT_PROMPT_MESSAGE) -> str:
    loop = asyncio.get_event_loop()
    if self._enabled and self._session:
        with patch_stdout():  # предотвращает конфликт с Rich Live
            return await loop.run_in_executor(
                None, lambda: self._session.prompt(message).strip()
            )
    else:
        return await loop.run_in_executor(None, self._blocking_input)
```

---

## 7. Конфигурация (config.py)

```python
# Console UI Configuration
AGENT_RICH = os.getenv("AGENT_RICH", "1") != "0"      # 1=вкл, 0=plain text
AGENT_LIVE = os.getenv("AGENT_LIVE", "0") == "1"      # 1=Live обновления, 0=прямой вывод
AGENT_TUI = os.getenv("AGENT_TUI", "0") == "1"        # 1=alt-screen TUI
AGENT_THEME = os.getenv("AGENT_THEME", "auto")        # auto|8color|truecolor|high-contrast
```

**По умолчанию**: чистый вывод без Live (`AGENT_LIVE=0`), стандартные цвета (`auto`).

---

## 8. Использование в main.py

```python
console = get_console(enabled=AGENT_RICH)
user_input = get_input(enabled=AGENT_RICH)

# Live НЕ запускается автоматически — чистый вывод
console.print_welcome(...)

async def main():
    while True:
        text = await user_input.get_input()
        console.print_user_message(text)
        console.print_thinking()
        result = await agent_loop(text, session_id)
        console.print_thinking_done()
        console.print_agent_response(result)
```

**Важно**: `console.start_live()` и `console.stop_live()` вызываются **только по необходимости** (например, для длительных операций). По умолчанию — прямой вывод.

---

## 9. Тестирование

- [ ] `AGENT_RICH=0` → plain text, работает
- [ ] `AGENT_LIVE=1` в TTY → спиннер на месте, нет мерцания
- [ ] `AGENT_TUI=1` в TTY → alt-screen, восстановление при выходе
- [ ] `AGENT_THEME=high-contrast` → яркие цвета
- [ ] Resize терминала → не ломается
- [ ] Ctrl+C при thinking → чистый выход
- [ ] Alt+Enter ввод → новая строка
- [ ] Ctrl+R → поиск по истории

---

## 10. Структура файлов

```
console/
├── __init__.py           # Экспорты, синглтоны get_console/get_input
├── display.py            # AgentConsole (Live+Layout, буферизация, панели)
├── input_handler.py      # AgentInput (Prompt Toolkit, key bindings)
├── theme.py              # Темы (8color, truecolor, high-contrast, auto)
└── config.py             # Переменные окружения AGENT_*
```

---

*Обновлено после реализации AgentAnufry console v2.0*