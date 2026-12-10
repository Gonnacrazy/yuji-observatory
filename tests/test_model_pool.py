import asyncio
import json

import httpx
import pytest
from fastapi.testclient import TestClient

from backend import agents, config
from backend.db import init_db, one
from backend.main import app
from backend.pipeline import create_task, ingest
from backend.sources import Item


def profile(name, *, key='', in_pool=False):
    return {'id': name, 'label': name.upper(), 'base_url': f'https://{name}.invalid/v1/',
            'model': f'model-{name}', 'api_key': key, 'in_pool': in_pool}


def save(client, profiles, *, default='default', enabled=False):
    return client.patch('/api/settings', json={
        'daily_budget': 10000, 'task_budget': 10000, 'collector_enabled': False,
        'model_pool': {'enabled': enabled, 'default_id': default, 'profiles': profiles},
    })


def test_existing_model_migrates_without_exposing_or_losing_key(tmp_path, monkeypatch):
    monkeypatch.setattr(config, 'ROOT', tmp_path)
    monkeypatch.setattr(config, 'LLM_BASE', 'https://legacy.invalid/v1')
    monkeypatch.setattr(config, 'LLM_MODEL', 'legacy-model')
    monkeypatch.setattr(config, 'LLM_KEY', 'test-legacy-secret')
    client = TestClient(app)
    response = client.get('/api/settings')
    pool = response.json()['model_pool']
    assert pool['default_id'] == 'legacy' and not pool['enabled']
    existing = pool['profiles'][0]
    assert existing['has_key']
    assert 'test-legacy-secret' not in response.text
    assert save(client, [existing, profile('other', key='test-new-secret')], default='legacy').status_code == 200
    stored = one("SELECT encrypted_key FROM model_profiles WHERE id='legacy'")['encrypted_key']
    assert stored and 'test-legacy-secret' not in stored
    assert 'test-new-secret' not in (tmp_path / '.env').read_text()
    monkeypatch.setattr(config, 'LLM_KEY', '')
    init_db()
    renewed = client.get('/api/settings').json()['model_pool']
    assert save(client, renewed['profiles'], default='legacy').status_code == 200
    route = agents.reserve(create_task('brief'), 100)
    assert (route.model, route.api_key) == ('legacy-model', 'test-legacy-secret')
    assert 'api_key' not in renewed['profiles'][1]
    assert renewed['profiles'][1]['has_key']


def test_rotating_tasks_use_only_participants_and_same_route_for_verification(tmp_path, monkeypatch):
    monkeypatch.setattr(config, 'ROOT', tmp_path)
    client = TestClient(app)
    profiles = [profile('default', key='key-default'),
                profile('a', key='key-a', in_pool=True), profile('b', key='key-b', in_pool=True)]
    assert save(client, profiles, enabled=True).status_code == 200
    _, ids = ingest('manual', [Item('用于测试轮询的事件', 'https://example.org/a')])
    event = next(iter(ids))
    doc_id = one('SELECT id FROM documents')['id']
    calls = []

    def send(req):
        body = json.loads(req.content)
        calls.append((req.url.host, req.url.path, body['model'], req.headers['Authorization']))
        output = {'passed': True} if body['messages'][0]['content'].startswith('你是独立证据核验员') else {
            'summary': '测试结论', 'findings': [{'text': '测试材料', 'evidence_ids': [doc_id]}],
        }
        return httpx.Response(200, json={'choices': [{'message': {'content': json.dumps(output)}}],
                                        'usage': {'prompt_tokens': 20, 'completion_tokens': 10}})

    real_client = httpx.AsyncClient
    monkeypatch.setattr(agents.httpx, 'AsyncClient', lambda **kw: real_client(transport=httpx.MockTransport(send), **kw))

    def run(kind, question):
        task = create_task(kind, event)
        asyncio.run(agents.run_agent(task, event, kind, question))
        row = one('SELECT status,result,model FROM tasks WHERE id=?', (task,))
        assert row['status'] == 'completed'
        return row

    assert run('verify', '复核')['model'] == 'model-a'
    assert json.loads(run('verify', '复核')['result'])['cached']
    init_db()
    assert run('question', '首次问题')['model'] == 'model-b'
    assert run('question', '另一个问题')['model'] == 'model-a'
    persisted = client.get('/api/settings').json()['model_pool']['profiles']
    assert save(client, persisted, enabled=False).status_code == 200
    assert run('question', '关闭轮询后')['model'] == 'model-default'
    assert calls == [(f'{name}.invalid', '/v1/chat/completions', f'model-{name}', f'Bearer key-{name}')
                     for name in ('a', 'a', 'b', 'a', 'default')]
    assert agents.budget()['used'] == 150


def test_invalid_settings_leave_existing_pool_usable(tmp_path, monkeypatch):
    monkeypatch.setattr(config, 'ROOT', tmp_path)
    client = TestClient(app)
    default = profile('default', key='test-default')
    assert save(client, [default]).status_code == 200
    assert save(client, [default], enabled=True).status_code == 422
    assert save(client, [default], default='missing').status_code == 422
    assert save(client, [default, profile('other', in_pool=True)], enabled=True).status_code == 422
    response = save(client, [{**default, 'api_key': '', 'base_url': 'https://other.invalid/v1'}])
    assert response.status_code == 422
    response = save(client, [{**default, 'api_key': 'test-must-not-be-reflected', 'model': 'x' * 151}])
    assert response.status_code == 422 and 'test-must-not-be-reflected' not in response.text
    assert agents.reserve(create_task('brief'), 100).api_key == 'test-default'


@pytest.mark.parametrize(('base_url','reason','content','error'), [
    ('https://api.deepseek.com/v1','stop','{"summary":"可解析"}',None),
    ('https://gateway.invalid/v1','stop','<think>略</think>\n报告如下：\n```json\n{"summary":"可解析"}\n```',None),
    ('https://api.deepseek.com/v1','length','{"summary":"部分结果', '输出达到长度上限'),
    ('https://api.deepseek.com/v1','stop','     ', '报告正文为空'),
])
def test_compact_report_format_keeps_usage_and_avoids_retry(monkeypatch,base_url,reason,content,error):
    route = agents.model_pool.Route('报告线路',base_url,'deepseek-flash','test-key')
    task_id = create_task('patrol_report')
    calls = []

    def reply(request):
        body = json.loads(request.content)
        calls.append(body)
        if request.url.host=='api.deepseek.com':
            assert body['response_format']=={'type':'json_object'}
            assert body['thinking']=={'type':'disabled'}
        else:
            assert 'response_format' not in body and 'thinking' not in body
        return httpx.Response(200,json={
            'choices':[{'finish_reason':reason,'message':{'content':content}}],
            'usage':{'prompt_tokens':100,'completion_tokens':40},
        })

    real_client = httpx.AsyncClient
    monkeypatch.setattr(agents.httpx,'AsyncClient',lambda **kw: real_client(transport=httpx.MockTransport(reply),**kw))
    monkeypatch.setattr(agents.model_pool,'next_route',lambda _db: route)
    if error:
        with pytest.raises(ValueError,match=error):
            asyncio.run(agents.model_call(task_id,'返回 JSON','测试',700,compact_json=True))
    else:
        assert asyncio.run(agents.model_call(task_id,'返回 JSON','测试',700,compact_json=True)) == {'summary':'可解析'}
    assert len(calls)==1
    assert one('SELECT input_tokens,output_tokens,reserved_tokens FROM tasks WHERE id=?',(task_id,)) == {
        'input_tokens':100,'output_tokens':40,'reserved_tokens':0,
    }
