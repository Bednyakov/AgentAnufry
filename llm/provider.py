"""
Базовый класс для LLM провайдеров
"""

import asyncio
from abc import ABC
from typing import Any

from openai import AsyncOpenAI
from openai.types.chat import ChatCompletion

from config import LLM_MAX_RETRIES, LLM_RETRY_BASE_DELAY
from llm.budget import get_request_budget
from llm.errors import RETRYABLE_TYPES, LLMBudgetExceeded, LLMError, classify_llm_error


class LLMProvider(ABC):
    """Базовый класс для всех LLM провайдеров."""

    def __init__(
        self,
        api_key: str,
        base_url: str,
        model: str,
        temperature: float = 0.1,
        max_tokens: int = 4096,
        timeout: int = 300,
        supports_functions: bool = True,
        max_retries: int | None = None,
        retry_base_delay: float | None = None,
    ):
        self.api_key = api_key
        self.base_url = base_url
        self.model = model
        self.temperature = temperature
        self.max_tokens = max_tokens
        self.timeout = timeout
        self.supports_functions = supports_functions
        self.max_retries = LLM_MAX_RETRIES if max_retries is None else max_retries
        self.retry_base_delay = (
            LLM_RETRY_BASE_DELAY if retry_base_delay is None else retry_base_delay
        )

        # Создаем клиент OpenAI (работает с OpenAI-совместимыми API)
        self.client = AsyncOpenAI(
            api_key=api_key,
            base_url=base_url,
            timeout=timeout,
        )

    async def create_completion(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        tool_choice: str = "auto",
        **kwargs,
    ) -> ChatCompletion:
        """
        Создает completion запрос к LLM.

        Ошибки rate_limit/server/timeout ретраятся с экспоненциальным backoff;
        auth и прочие — сразу. После исчерпания попыток — LLMBudgetExceeded
        с типом ошибки (I7).

        Args:
            messages: Список сообщений в формате OpenAI
            tools: Список доступных инструментов (functions)
            tool_choice: Стратегия выбора инструментов ("auto", "none", или конкретный инструмент)
            **kwargs: Дополнительные параметры

        Returns:
            ChatCompletion объект
        """
        # Базовые параметры
        params = {
            "model": self.model,
            "messages": messages,
            "temperature": kwargs.get("temperature", self.temperature),
            "max_tokens": kwargs.get("max_tokens", self.max_tokens),
        }

        # Добавляем tools только если провайдер их поддерживает
        if self.supports_functions and tools:
            params["tools"] = tools
            params["tool_choice"] = tool_choice

        max_attempts = max(1, int(self.max_retries))
        last_error: Exception | None = None
        last_type = "other"
        for attempt in range(1, max_attempts + 1):
            if attempt > 1:
                # Повторная попытка — тоже LLM-запрос из бюджета (I7)
                get_request_budget().charge()
            try:
                return await self.client.chat.completions.create(**params)
            except Exception as exc:
                error_type = classify_llm_error(exc)
                last_error, last_type = exc, error_type
                if error_type not in RETRYABLE_TYPES:
                    message = (
                        f"Ошибка авторизации LLM: проверьте LLM_API_KEY и LLM_BASE_URL ({exc})"
                        if error_type == "auth"
                        else f"Ошибка LLM ({error_type}): {exc}"
                    )
                    raise LLMError(message, error_type=error_type, attempts=attempt) from exc
                if attempt < max_attempts:
                    await asyncio.sleep(self.retry_base_delay * (2 ** (attempt - 1)))
        raise LLMBudgetExceeded(
            f"Исчерпаны попытки запроса к LLM ({max_attempts}, тип ошибки: {last_type})",
            error_type=last_type,
            attempts=max_attempts,
        ) from last_error

    def get_info(self) -> dict[str, Any]:
        """Возвращает информацию о провайдере."""
        return {
            "provider": self.__class__.__name__,
            "base_url": self.base_url,
            "model": self.model,
            "supports_functions": self.supports_functions,
            "temperature": self.temperature,
            "max_tokens": self.max_tokens,
        }


class OpenAIProvider(LLMProvider):
    """Провайдер для OpenAI API."""

    def __init__(self, api_key: str, base_url: str, model: str, **kwargs):
        super().__init__(
            api_key=api_key, base_url=base_url, model=model, supports_functions=True, **kwargs
        )


class OpenRouterProvider(LLMProvider):
    """Провайдер для OpenRouter API (с поддержкой prompt caching)."""

    def __init__(self, api_key: str, base_url: str, model: str, **kwargs):
        super().__init__(
            api_key=api_key, base_url=base_url, model=model, supports_functions=True, **kwargs
        )
        # Enable prompt caching for OpenRouter
        self.client = AsyncOpenAI(
            api_key=api_key,
            base_url=base_url,
            timeout=self.timeout,
            default_headers={
                "HTTP-Referer": "https://github.com/AgentAnufry",
                "X-Title": "AgentAnufry",
            },
        )


class OllamaProvider(LLMProvider):
    """Провайдер для Ollama (локальная LLM)."""

    def __init__(self, api_key: str, base_url: str, model: str, **kwargs):
        super().__init__(
            api_key=api_key or "ollama",  # Ollama не требует ключ
            base_url=base_url,
            model=model,
            supports_functions=True,  # Ollama поддерживает function calling
            **kwargs,
        )


class LMStudioProvider(LLMProvider):
    """Провайдер для LM Studio (локальная LLM)."""

    def __init__(self, api_key: str, base_url: str, model: str, **kwargs):
        super().__init__(
            api_key=api_key or "lm-studio",
            base_url=base_url,
            model=model,
            supports_functions=True,
            **kwargs,
        )


class LocalAIProvider(LLMProvider):
    """Провайдер для LocalAI (локальная LLM)."""

    def __init__(self, api_key: str, base_url: str, model: str, **kwargs):
        super().__init__(
            api_key=api_key or "local-ai",
            base_url=base_url,
            model=model,
            supports_functions=True,
            **kwargs,
        )


class VLLMProvider(LLMProvider):
    """Провайдер для vLLM (локальная LLM)."""

    def __init__(self, api_key: str, base_url: str, model: str, **kwargs):
        super().__init__(
            api_key=api_key or "vllm",
            base_url=base_url,
            model=model,
            supports_functions=True,
            **kwargs,
        )


class TextGenProvider(LLMProvider):
    """Провайдер для Text Generation WebUI (oobabooga)."""

    def __init__(self, api_key: str, base_url: str, model: str, **kwargs):
        super().__init__(
            api_key=api_key or "textgen",
            base_url=base_url,
            model=model,
            supports_functions=False,  # Text Generation WebUI может не поддерживать function calling
            **kwargs,
        )
