"""Общие фикстуры тестов."""

import pytest


@pytest.fixture()
def db_path(tmp_path):
    """Путь к временной БД — каждый тест получает чистую схему."""
    return str(tmp_path / "test_memory.db")
