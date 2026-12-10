import asyncio
from datetime import date, datetime, timedelta
import json
import time

from fastapi.testclient import TestClient
import pytest

from backend import campaign_reports, campaign_sources, campaigns, config
from backend.db import TZ, connection, one
from backend.main import app
from backend.pipeline import ingest
from backend.sources import Item


def at(day, clock='12:00'):
    return datetime.fromisoformat(day.isoformat()+'T'+clock).replace(tzinfo=TZ)


def material(day, title, slug):
    return Item(title,f'https://example.org/{slug}',title+'的具体内容','fulltext',at(day).isoformat())


def create(client, **kwargs):
    data={'name':'城市公交专项','start_date':datetime.now(TZ).date().isoformat(),
          'terms':['城市公交'],'sources':['chinanews'],**kwargs}
    response=client.post('/api/campaigns',json=data)
    assert response.status_code==200,response.text
    return '/api/campaigns/'+response.json()['id']


def finish_queued():
    run=campaigns.read_run()
    assert run
    asyncio.run(campaigns.execute_run(run))


def report_result(client, path, rid):
    for _ in range(60):
        record=next(r for r in client.get(path).json()['reports'] if r['id']==rid)
        if record['state'] not in ('queued','running'):
            return record
        time.sleep(.03)
    pytest.fail('Report worker did not finish')


def test_campaign_backfill_isolated_and_rules_report_has_reusable_citations(monkeypatch):
    yesterday=datetime.now(TZ).date()-timedelta(days=1)
    ingest('chinanews',[material(yesterday,'城市公交发布调整公告','transit'),
                       material(yesterday,'另一条体育新闻','sports')])
    with connection() as db:
        db.execute("UPDATE documents SET archived=1 WHERE url LIKE '%/transit'")

    async def unauthorized_model_call(*args):
        pytest.fail('Background or rules work attempted to call the model')

    monkeypatch.setattr(campaign_reports,'model_call',unauthorized_model_call)
    with TestClient(app) as client:
        path=create(client,history_mode='date',history_start=yesterday.isoformat())
        other=create(client,terms=['体育赛事'])
        finish_queued()
        detail=client.get(path).json()
        assert detail['days']==[{'day':yesterday.isoformat(),'total':1,'source_count':1}]
        assert detail['runs'][0]['sources'][0]['status']=='local_only'
        rows=client.get(path+'/materials',params={'day':yesterday,'q':'调整'}).json()
        assert rows['total']==1 and rows['materials'][0]['time_basis']=='原文发布时间'
        assert client.get(other+'/materials').json()['total']==0
        assert client.get(path+'/materials',params={'q':'体育'}).json()['total']==0
        assert one('SELECT archived FROM documents WHERE url LIKE ?',('%/transit',))['archived']==1

        with connection() as db:
            db.execute("UPDATE campaign_runs SET created_at=? WHERE id=?",
                       (at(yesterday).isoformat(),detail['runs'][0]['id']))
        assert client.post(path+'/runs',json={'kind':'history'}).status_code==200
        finish_queued()
        assert client.get(path).json()['total']==1

        request=client.post(path+'/reports',json={'mode':'rules','day_from':yesterday.isoformat()})
        result=report_result(client,path,request.json()['id'])
        assert result['state']=='completed' and result['tokens']==0
        assert result['content']['findings'][0]['evidence_ids']==[rows['materials'][0]['id']]
        assert client.post(path+'/reports',json={'mode':'rules','day_from':yesterday.isoformat()}).json()['cached']
        assert client.post(path+'/reports',json={'mode':'agent'}).status_code==409
        assert client.post(path+'/reports',json={'day_from':datetime.now(TZ).date().isoformat()}).status_code==422


def test_schedule_limits_retries_and_pause():
    with TestClient(app) as client:
        day=datetime.now(TZ).date()
        path=create(client,frequency=2,end_date=day.isoformat())
        cid=path.rsplit('/',1)[-1]
        campaigns.assign_due(at(day,'09:29'))
        assert not client.get(path).json()['runs']
        campaigns.assign_due(at(day,'09:35'))
        campaigns.assign_due(at(day,'09:36'))
        assert len(client.get(path).json()['runs'])==1
        finish_queued()
        campaigns.assign_due(at(day,'12:00'))
        assert len(client.get(path).json()['runs'])==1
        assert client.post(path+'/state/pause').json()['state']=='paused'
        campaigns.assign_due(at(day,'18:59'))
        assert len(client.get(path).json()['runs'])==1
        assert client.post(path+'/state/resume').json()['state']=='active'
        campaigns.assign_due(at(day,'19:00'))
        assert len(client.get(path).json()['runs'])==2
        finish_queued()
        campaigns.assign_due(at(day+timedelta(days=1),'19:00'))
        assert len(client.get(path).json()['runs'])==2
        assert client.post(path+'/runs',json={}).status_code==409
        assert campaigns.require_campaign(cid)['frequency']==2


def test_agent_is_opt_in_and_keeps_accounted_tokens(monkeypatch):
    monkeypatch.setattr(config,'LLM_KEY','test-key')
    monkeypatch.setattr(config,'LLM_BASE','https://example.org')
    monkeypatch.setattr(config,'LLM_MODEL','test-model')
    calls=[]

    async def model_call(task, system, prompt, output):
        calls.append((system,prompt,output))
        evidence=json.loads(prompt)['代表性材料'][0]['id']
        with connection() as db:
            db.execute('UPDATE tasks SET input_tokens=200,output_tokens=30 WHERE id=?',(task,))
        references=[evidence,99999] if '无效引用' in prompt else [evidence]
        return {'summary':'公交发布服务调整。','findings':[{'text':'公告披露了服务变化。','evidence_ids':references}],
                'uncertainties':['尚待后续材料。'],'next_actions':['复核最新公告。']}

    monkeypatch.setattr(campaign_reports,'model_call',model_call)
    earlier=datetime.now(TZ).date()-timedelta(days=1)
    ingest('chinanews',[material(earlier,'城市公交服务调整原文','updates')])
    with TestClient(app) as client:
        path=create(client,history_mode='all')
        finish_queued()
        assert not calls
        response=client.post(path+'/reports',json={'mode':'agent','focus':'关注调整与反馈'})
        record=report_result(client,path,response.json()['id'])
        assert record['state']=='completed',record['error']
        assert record['tokens']==230 and len(calls)==1
        assert '关注调整与反馈' in calls[0][1]
        assert record['content']['findings'][0]['evidence_ids']==[record['content']['evidence'][0]['id']]
        assert client.post(path+'/reports',json={'mode':'agent','focus':'关注调整与反馈'}).json()['cached']
        assert len(calls)==1
        invalid=client.post(path+'/reports',json={'mode':'agent','focus':'无效引用'})
        failed=report_result(client,path,invalid.json()['id'])
        assert failed['state']=='failed' and failed['tokens']==230 and failed['content'] is None


def test_nvd_historical_windows_start_at_recent_end(monkeypatch):
    requests=[]

    async def get_json(client,url,params):
        requests.append(params)
        return {'vulnerabilities':[],'totalResults':0}

    monkeypatch.setattr(campaign_sources,'get_json',get_json)
    high=at(date(2026,12,1)).isoformat()
    first=asyncio.run(campaign_sources.nvd_range(None,None,high,True))
    second=asyncio.run(campaign_sources.nvd_range(None,None,high,True,first.cursor))
    assert first.more and second.more
    assert requests[0]['pubStartDate'].startswith('2026-11-01')
    assert requests[1]['pubEndDate'].startswith('2026-11-01')
    assert requests[1]['pubStartDate'].startswith('2026-10-02')
