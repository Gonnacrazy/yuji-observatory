import pytest

from backend import config
from backend.db import init_db
from backend.sources import register_sources


@pytest.fixture(autouse=True)
def isolated_database(tmp_path, monkeypatch):
    monkeypatch.setattr(config, 'DB_PATH', tmp_path / 'test.db')
    monkeypatch.setattr(config, 'COLLECTOR_ENABLED', False)
    monkeypatch.setattr(config, 'LLM_KEY', '')
    monkeypatch.setattr(config, 'LLM_BASE', '')
    monkeypatch.setattr(config, 'LLM_MODEL', '')
    monkeypatch.setattr(config, 'API_TOKEN', '')
    monkeypatch.setattr(config, 'DAILY_BUDGET', 10000)
    monkeypatch.setattr(config, 'TASK_BUDGET', 10000)
    init_db()
    register_sources()
