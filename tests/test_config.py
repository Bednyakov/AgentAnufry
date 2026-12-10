"""Smoke-тесты конфигурации и импортабельности модулей."""


def test_config_limits_are_int():
    from config import LLM_MAX_TOKENS, LLM_TIMEOUT, MAX_ITERATIONS

    assert isinstance(MAX_ITERATIONS, int) and MAX_ITERATIONS > 0
    assert isinstance(LLM_MAX_TOKENS, int) and LLM_MAX_TOKENS > 0
    assert isinstance(LLM_TIMEOUT, int) and LLM_TIMEOUT > 0


def test_provider_config_shape():
    from config import PROVIDER_CONFIGS, get_provider_config

    assert "openrouter" in PROVIDER_CONFIGS
    config = get_provider_config()
    for key in ("base_url", "api_key", "model", "supports_functions"):
        assert key in config


def test_core_modules_importable():
    """Ловим несовместимость зависимостей (rich, openai и т.п.) на раннем этапе."""
    import config  # noqa: F401
    import console  # noqa: F401
    import llm  # noqa: F401
    import memory  # noqa: F401
    import skills  # noqa: F401
    import tools  # noqa: F401


def test_registry_exposes_core_tools():
    from tools.registry import get_core_tools

    names = {tool["function"]["name"] for tool in get_core_tools()}
    assert names == {
        "run_shell",
        "read_file",
        "write_file",
        "list_dir",
        "tool_get_available",
        "tool_use",
    }
