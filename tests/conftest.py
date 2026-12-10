"""Общие фикстуры тестов."""

import pytest


@pytest.fixture()
def db_path(tmp_path):
    """Путь к временной БД — каждый тест получает чистую схему."""
    return str(tmp_path / "test_memory.db")


@pytest.fixture(autouse=True)
def fresh_llm_budget(monkeypatch):
    """Каждый тест получает чистый бюджет LLM-запросов; состояние откатывается после."""
    import llm.budget as budget_module

    monkeypatch.setattr(budget_module, "_budget", budget_module.RequestBudget())
