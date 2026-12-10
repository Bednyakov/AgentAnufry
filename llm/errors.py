"""
Классификация ошибок LLM-провайдера и структурированные исключения (I7).
"""

from openai import (
    APIStatusError,
    APITimeoutError,
    AuthenticationError,
    PermissionDeniedError,
    RateLimitError,
)

# Типы ошибок: rate_limit | auth | server | timeout | other | budget
RETRYABLE_TYPES = frozenset({"rate_limit", "server", "timeout"})


class LLMError(Exception):
    """Ошибка LLM-провайдера с типом (rate_limit/auth/server/timeout/other/budget)."""

    def __init__(self, message: str, *, error_type: str = "other", attempts: int = 0):
        super().__init__(message)
        self.error_type = error_type
        self.attempts = attempts


class LLMBudgetExceeded(LLMError):
    """Исчерпаны попытки/бюджет LLM-запросов."""

    def __init__(self, message: str, *, error_type: str = "budget", attempts: int = 0):
        super().__init__(message, error_type=error_type, attempts=attempts)


def classify_llm_error(exc: BaseException) -> str:
    """Классифицирует ошибку LLM: rate_limit | auth | server | timeout | other."""
    if isinstance(exc, RateLimitError):
        return "rate_limit"
    if isinstance(exc, AuthenticationError | PermissionDeniedError):
        return "auth"
    if isinstance(exc, APITimeoutError | TimeoutError):
        return "timeout"
    if isinstance(exc, APIStatusError):
        status = exc.status_code
        if status == 429:
            return "rate_limit"
        if status in (401, 403):
            return "auth"
        if 500 <= status < 600:
            return "server"
        return "other"
    text = str(exc).lower()
    if any(marker in text for marker in ("quota", "rate limit", "rate_limit", "ratelimit")):
        return "rate_limit"
    if "timeout" in text or "timed out" in text:
        return "timeout"
    return "other"
