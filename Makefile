# AgentAnufry — единая точка входа для всех рабочих процессов.
# Обязательные цели: make check прогоняется после КАЖДОЙ выполненной задачи (см. CONSTITUTION.md).

.PHONY: sync lint format test check run

## sync — установка зависимостей из uv.lock
sync:
	uv sync

## lint — статический анализ (ruff check)
lint:
	uv run ruff check .

## format — автоформатирование (ruff format)
format:
	uv run ruff format .

## test — юнит-тесты (pytest)
test:
	uv run pytest -q

## check — обязательный гейт: lint + test (красный = задача не сдана)
check: lint test

## run — запуск агента
run:
	uv run main.py
