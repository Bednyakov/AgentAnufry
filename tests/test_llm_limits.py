"""T007: лимиты и обработка ошибок LLM (инвариант I7 — лимиты как управляемый бюджет)."""

import asyncio
import sqlite3
from types import SimpleNamespace

import httpx2
import pytest
from openai import APITimeoutError, AuthenticationError, InternalServerError, RateLimitError


def _query(db_path: str, sql: str, params: tuple = ()) -> list[tuple]:
    conn = sqlite3.connect(db_path)
    try:
        return conn.execute(sql, params).fetchall()
    finally:
        conn.close()


def _rate_limit_error() -> RateLimitError:
    request = httpx2.Request("POST", "https://llm.test/v1/chat/completions")
    response = httpx2.Response(429, request=request)
    return RateLimitError("rate limited", response=response, body=None)


def _auth_error() -> AuthenticationError:
    request = httpx2.Request("POST", "https://llm.test/v1/chat/completions")
    response = httpx2.Response(401, request=request)
    return AuthenticationError("invalid api key", response=response, body=None)


class _FakeCompletions:
    """Мок client.chat.completions.create: выдаёт заданные исходы по порядку."""

    def __init__(self, outcomes: list):
        self._outcomes = list(outcomes)
        self.calls = 0

    async def create(self, **params):
        self.calls += 1
        outcome = self._outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


def _provider_with(outcomes: list, **provider_kwargs):
    """Провайдер с мок-клиентом вместо сети."""
    from llm.provider import OpenAIProvider

    provider = OpenAIProvider(
        api_key="test-key",
        base_url="https://llm.test/v1",
        model="test-model",
        **provider_kwargs,
    )
    fake = _FakeCompletions(outcomes)
    provider.client = SimpleNamespace(chat=SimpleNamespace(completions=fake))
    return provider, fake


@pytest.fixture()
def sleep_recorder(monkeypatch):
    """Записывает задержки backoff вместо реального ожидания."""
    delays: list[float] = []

    async def fake_sleep(delay):
        delays.append(delay)

    monkeypatch.setattr(asyncio, "sleep", fake_sleep)
    return delays


async def test_create_completion_retries_on_rate_limit(sleep_recorder):
    """429 дважды, затем успех: create_completion возвращает ответ, было 3 попытки."""
    provider, fake = _provider_with(
        [_rate_limit_error(), _rate_limit_error(), "ok"],
        max_retries=3,
        retry_base_delay=2,
    )

    response = await provider.create_completion(messages=[{"role": "user", "content": "hi"}])

    assert response == "ok"
    assert fake.calls == 3
    assert sleep_recorder == [2, 4]  # экспоненциальный backoff


async def test_create_completion_raises_after_exhausting_retries(sleep_recorder):
    """Все попытки 429 → исключение с типом rate_limit после исчерпания ретраев."""
    from llm.errors import LLMBudgetExceeded

    provider, fake = _provider_with(
        [_rate_limit_error(), _rate_limit_error(), _rate_limit_error()],
        max_retries=3,
        retry_base_delay=1,
    )

    with pytest.raises(LLMBudgetExceeded) as exc_info:
        await provider.create_completion(messages=[{"role": "user", "content": "hi"}])

    assert exc_info.value.error_type == "rate_limit"
    assert fake.calls == 3


async def test_auth_error_not_retried(sleep_recorder):
    """401 → сразу исключение с типом auth, ровно 1 вызов, без backoff."""
    from llm.errors import LLMError

    provider, fake = _provider_with([_auth_error()], max_retries=3, retry_base_delay=1)

    with pytest.raises(LLMError) as exc_info:
        await provider.create_completion(messages=[{"role": "user", "content": "hi"}])

    assert exc_info.value.error_type == "auth"
    assert fake.calls == 1
    assert sleep_recorder == []


async def test_create_completion_retries_on_server_and_timeout(sleep_recorder):
    """5xx и таймаут — ретраи с backoff (I7); после успеха исключение не всплывает."""
    request = httpx2.Request("POST", "https://llm.test/v1/chat/completions")
    server_error = InternalServerError(
        "boom", response=httpx2.Response(500, request=request), body=None
    )
    timeout_error = APITimeoutError(request=request)
    provider, fake = _provider_with(
        [server_error, timeout_error, "ok"], max_retries=3, retry_base_delay=1
    )

    response = await provider.create_completion(messages=[{"role": "user", "content": "hi"}])

    assert response == "ok"
    assert fake.calls == 3
    assert sleep_recorder == [1, 2]


async def test_request_budget_stops_loop(monkeypatch, tmp_path):
    """LLM_REQUEST_BUDGET=2: agent_loop завершается с limit_hit-чекпоинтом и структурированным статусом."""
    import llm.budget as budget_module
    from memory.checkpoints import CheckpointManager
    from tests.test_checkpoints import _completion_with_tool_call, _patch_agent_env

    main, db_file = _patch_agent_env(monkeypatch, tmp_path, [])

    async def always_tool_call(messages, tools=None, tool_choice="auto", **kwargs):
        return _completion_with_tool_call()

    monkeypatch.setattr(main.llm_provider, "create_completion", always_tool_call)
    monkeypatch.setattr(main, "MAX_ITERATIONS", 10)
    budget_module.reset_request_budget(2)

    result = await main.agent_loop("долгая задача", "sess-budget")

    assert isinstance(result, dict)
    assert result["status"] == "limit_hit"
    assert "бюджет" in result["message"].lower()
    assert result["checkpoint_id"] is not None
    assert result["task_id"] is not None
    checkpoints = CheckpointManager(db_path=db_file).list_checkpoints("sess-budget")
    assert [c["status"] for c in checkpoints] == ["in_progress", "in_progress", "limit_hit"]
    assert checkpoints[-1]["iteration"] == 2
    # Попытка зафиксирована, состояние не потеряно (I2, I7)
    attempts = _query(db_file, "SELECT success FROM task_attempts")
    assert attempts and attempts[0][0] == 0
    tasks = _query(db_file, "SELECT status FROM tasks WHERE session_id = ?", ("sess-budget",))
    assert tasks == [("in_progress",)]


async def test_llm_error_leaves_checkpoint(monkeypatch, tmp_path):
    """Постоянная ошибка LLM после ретраев: в БД чекпоинт error и запись в task_attempts."""
    from llm.errors import LLMBudgetExceeded
    from memory.checkpoints import CheckpointManager
    from tests.test_checkpoints import _patch_agent_env

    main, db_file = _patch_agent_env(monkeypatch, tmp_path, [])

    async def persistent_error(messages, tools=None, tool_choice="auto", **kwargs):
        raise LLMBudgetExceeded(
            "Исчерпаны попытки запроса к LLM", error_type="rate_limit", attempts=3
        )

    monkeypatch.setattr(main.llm_provider, "create_completion", persistent_error)

    with pytest.raises(LLMBudgetExceeded):
        await main.agent_loop("задача", "sess-llm-err")

    loaded = CheckpointManager(db_path=db_file).load_latest_checkpoint("sess-llm-err")
    assert loaded is not None
    assert loaded["status"] == "error"
    assert loaded["messages"][1] == {"role": "user", "content": "задача"}
    attempts = _query(db_file, "SELECT success, error_message FROM task_attempts")
    assert len(attempts) == 1
    assert attempts[0][0] == 0
    assert attempts[0][1]


async def test_add_conversation_without_llm(db_path):
    """add_conversation(..., importance=5) не вызывает LLM-классификатор."""
    from memory.manager import MemoryManager

    manager = MemoryManager(db_path=db_path)
    calls: list = []

    async def counting_create(**params):
        calls.append(params)
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content="5"))])

    manager.llm_client = SimpleNamespace(
        chat=SimpleNamespace(completions=SimpleNamespace(create=counting_create))
    )

    await manager.add_conversation("s1", "user", "ок, понял", importance=5)

    assert calls == []
    assert _query(db_path, "SELECT importance FROM conversations") == [(5,)]


async def test_classify_retries_bounded(db_path):
    """classify_importance при постоянной ошибке делает не больше 1 + retries попыток."""
    from memory.manager import MemoryManager

    manager = MemoryManager(db_path=db_path)
    manager.classifier_max_retries = 1
    calls: list = []

    async def always_fail(**params):
        calls.append(params)
        raise RuntimeError("LLM недоступен")

    manager.llm_client = SimpleNamespace(
        chat=SimpleNamespace(completions=SimpleNamespace(create=always_fail))
    )

    importance = await manager.classify_importance("важный факт о системе", "Роль: user")

    assert len(calls) <= 1 + manager.classifier_max_retries
    assert 1 <= importance <= 10


async def test_classifier_disabled_uses_heuristic(db_path):
    """IMPORTANCE_CLASSIFIER_ENABLED=false: классификация без LLM (эвристика)."""
    from memory.manager import MemoryManager

    manager = MemoryManager(db_path=db_path)
    manager.classifier_enabled = False
    calls: list = []

    async def counting_create(**params):
        calls.append(params)
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content="5"))])

    manager.llm_client = SimpleNamespace(
        chat=SimpleNamespace(completions=SimpleNamespace(create=counting_create))
    )

    importance = await manager.classify_importance("факт", "Роль: user")

    assert calls == []
    assert 1 <= importance <= 10


async def test_classify_charges_request_budget(db_path, monkeypatch):
    """Каждый LLM-вызов классификатора учитывается в бюджете запросов (I7)."""
    import llm.budget as budget_module
    from memory.manager import MemoryManager

    budget = budget_module.reset_request_budget(5)
    manager = MemoryManager(db_path=db_path)

    async def ok(**params):
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content="7"))])

    manager.llm_client = SimpleNamespace(
        chat=SimpleNamespace(completions=SimpleNamespace(create=ok))
    )

    assert await manager.classify_importance("первый факт") == 7
    assert budget.used == 1
    assert await manager.classify_importance("второй факт") == 7
    assert budget.used == 2


async def test_classify_importance_respects_budget(db_path, monkeypatch):
    """Исчерпанный бюджет: классификатор не ходит в LLM и откатывается на эвристику."""
    import llm.budget as budget_module
    from memory.manager import MemoryManager

    budget = budget_module.reset_request_budget(1)
    budget.used = 1  # бюджет исчерпан
    manager = MemoryManager(db_path=db_path)
    calls: list = []

    async def counting_create(**params):
        calls.append(params)
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content="9"))])

    manager.llm_client = SimpleNamespace(
        chat=SimpleNamespace(completions=SimpleNamespace(create=counting_create))
    )

    importance = await manager.classify_importance("факт", "")

    assert calls == []
    assert 1 <= importance <= 10
