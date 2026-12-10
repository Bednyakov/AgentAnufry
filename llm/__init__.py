"""
LLM Provider Module

Модуль для работы с различными LLM провайдерами через единый интерфейс.
Поддерживает OpenAI API, локальные LLM (Ollama, LM Studio, LocalAI, vLLM) и другие.
"""

from .factory import create_llm_provider
from .provider import LLMProvider

__all__ = ["LLMProvider", "create_llm_provider"]
