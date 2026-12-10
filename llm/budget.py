"""
Счётчик бюджета LLM-запросов на сессию (инвариант I7 — лимиты как управляемый бюджет).
Каждый LLM-запрос (включая скрытые вызовы классификатора) списывает одну единицу.
"""

from config import LLM_REQUEST_BUDGET
from llm.errors import LLMBudgetExceeded


class RequestBudget:
    """Счётчик LLM-запросов; limit <= 0 — без лимита."""

    def __init__(self, limit: int | None = None):
        self.limit = LLM_REQUEST_BUDGET if limit is None else limit
        self.used = 0

    @property
    def unlimited(self) -> bool:
        return self.limit <= 0

    def charge(self) -> None:
        """Учитывает один LLM-запрос; при исчерпании бюджета — LLMBudgetExceeded."""
        if not self.unlimited and self.used >= self.limit:
            raise LLMBudgetExceeded(
                f"Исчерпан бюджет LLM-запросов ({self.limit})",
                error_type="budget",
                attempts=self.used,
            )
        self.used += 1


_budget: RequestBudget | None = None


def get_request_budget() -> RequestBudget:
    """Возвращает счётчик бюджета текущей сессии."""
    global _budget
    if _budget is None:
        _budget = RequestBudget()
    return _budget


def reset_request_budget(limit: int | None = None) -> RequestBudget:
    """Новый счётчик бюджета (тесты, новый запуск сессии)."""
    global _budget
    _budget = RequestBudget(limit)
    return _budget
