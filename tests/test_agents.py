import asyncio
import json

import httpx
import pytest

from backend import agents, config
from backend.db import one
from backend.pipeline import create_task, ingest
from backend.sources import Item


def configure(monkeypatch, handler):
    monkeypatch.setattr(config, 'LLM_KEY', 'test-key-never-used-on-network')
    monkeypatch.setattr(config, 'LLM_MODEL', 'test-model')
    monkeypatch.setattr(config, 'LLM_BASE', 'https://mock.invalid/v1')
    real_client = httpx.AsyncClient
    monkeypatch.setattr(agents.httpx, 'AsyncClient', lambda **kw: real_client(transport=httpx.MockTransport(handler), **kw))


def test_model_analysis_and_verifier_use_real_schema_and_account_usage(monkeypatch):
    _, ids = ingest('manual', [Item('需要验证的材料标题', 'https://example.org/1', '此材料为测试输入。')])
    eid = next(iter(ids))
    doc_id = one('SELECT id FROM documents')['id']
    calls = []

    def handler(request):
        body = json.loads(request.content)
        calls.append(body)
        result = {'summary': '根据材料整理', 'findings': [{'text': '材料表达的内容', 'evidence_ids': [doc_id]}]} if len(calls) == 1 else {'passed': True, 'issues': []}
        return httpx.Response(200, json={'choices': [{'message': {'content': json.dumps(result)}}], 'usage': {'prompt_tokens': 120, 'completion_tokens': 50}})

    configure(monkeypatch, handler)
    task = create_task('verify', eid)
    asyncio.run(agents.run_agent(task, eid, 'verify', '核验材料'))
    row = one('SELECT * FROM tasks WHERE id=?', (task,))
    assert row['status'] == 'completed'
    assert json.loads(row['result'])['verified'] is True
    assert row['input_tokens'] == 240 and row['output_tokens'] == 100
    assert row['reserved_tokens'] == 0
    assert len(calls) == 2
    cached = create_task('verify', eid)
    asyncio.run(agents.run_agent(cached, eid, 'verify', '核验材料'))
    assert json.loads(one('SELECT result FROM tasks WHERE id=?', (cached,))['result'])['cached']
    assert len(calls) == 2


def test_model_forged_citation_never_publishes_revision(monkeypatch):
    _, ids = ingest('manual', [Item('不应接受虚构引用', 'https://example.org/1')])
    eid = next(iter(ids))

    def handler(request):
        result = {'summary': '不可信输出', 'findings': [{'text': '没有根据的表述', 'evidence_ids': [9999]}]}
        return httpx.Response(200, json={'choices': [{'message': {'content': json.dumps(result)}}], 'usage': {'prompt_tokens': 80, 'completion_tokens': 30}})

    configure(monkeypatch, handler)
    task = create_task('brief', eid)
    asyncio.run(agents.run_agent(task, eid, 'brief', ''))
    assert one('SELECT status FROM tasks WHERE id=?', (task,))['status'] == 'failed'
    assert one('SELECT COUNT(*) n FROM revisions')['n'] == 0
    assert agents.budget()['used'] == 110


def test_transport_failure_accounts_reserved_cost_conservatively(monkeypatch):
    def handler(request):
        raise httpx.ReadTimeout('test timeout')

    configure(monkeypatch, handler)
    task = create_task('brief')
    with pytest.raises(httpx.ReadTimeout):
        asyncio.run(agents.model_call(task, 'system', 'prompt', 100))
    row = one('SELECT * FROM tasks WHERE id=?', (task,))
    assert row['usage_estimated'] == 1
    assert row['input_tokens'] + row['output_tokens'] > 100
    assert row['reserved_tokens'] == 0


def test_budget_exhaustion_does_not_call_provider(monkeypatch):
    calls = []
    configure(monkeypatch, lambda req: calls.append(req))
    monkeypatch.setattr(config, 'DAILY_BUDGET', 10)
    with pytest.raises(ValueError):
        asyncio.run(agents.model_call(create_task('brief'), 'system', 'prompt', 100))
    assert calls == []
