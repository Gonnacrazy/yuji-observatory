import asyncio
import json
from threading import Event
from time import monotonic, sleep

from fastapi.testclient import TestClient

from backend import config, patrol_work
from backend.db import connection, now
from backend.main import app
from backend.pipeline import ingest
from backend.sources import Item


def conditions(*, platforms=(), sources=()):
    return {'enabled':False,'topics':[],'keywords':['食品召回'],'platforms':list(platforms),
            'source_ids':list(sources),'max_items':5}


def wait_for(client, rid, success):
    deadline = monotonic()+10
    while monotonic()<deadline:
        detail = client.get(f'/api/patrol/runs/{rid}').json()
        if success(detail):
            return detail
        sleep(.04)
    raise AssertionError(f'Task stuck at {detail["status"]}, {detail["progress"]}')


def test_pause_and_resume_preserve_completed_sources_with_global_collection_disabled(monkeypatch):
    calls = []

    async def feed(source):
        sid = source['id']
        calls.append(sid)
        if sid=='jiemian' and calls.count(sid)==1:
            await asyncio.sleep(30)
        return [Item(f'食品召回公告 {sid}',f'https://example.org/{sid}')]

    monkeypatch.setattr(patrol_work,'fetch_source',feed)
    with TestClient(app) as client:
        assert not config.COLLECTOR_ENABLED
        ingest('manual',[Item('食品召回已有材料','https://example.org/existing')])
        body = {'conditions':conditions(sources=('baidu','jiemian')),'assess':False}
        rid = client.post('/api/patrol/run',json=body).json()['id']
        active = wait_for(client,rid,lambda d:d['analysis'] and d['progress'].get('active_source')=='界面新闻·快讯')
        assert not active['analysis']['content']['assessed']
        assert any('已有材料' in c['title'] for c in active['analysis']['content']['candidates'])
        assert client.post(f'/api/patrol/runs/{rid}/pause').is_success
        wait_for(client,rid,lambda d:d['status']=='paused')
        assert calls == ['baidu','jiemian']
        assert client.post(f'/api/patrol/runs/{rid}/resume').is_success
        result = wait_for(client,rid,lambda d:d['status']=='completed')
        assert calls == ['baidu','jiemian','jiemian']
        assert result['progress']['public']['jiemian']['added']==1
        assert any(d['url']=='https://example.org/jiemian' for c in result['analysis']['content']['candidates'] for d in c['evidence'])
        assert client.post(f'/api/patrol/runs/{rid}/assess').is_success
        assessed = wait_for(client,rid,lambda d:d['status']=='completed')
        assert assessed['analysis']['content']['assessed']
        assert calls == ['baidu','jiemian','jiemian']


def test_successful_platform_and_agent_report_are_part_of_same_independent_run(monkeypatch):
    calls = []

    async def sample(jid, platform, terms, maximum, headed):
        calls.append((platform,terms,maximum,headed))
        ingest('social-wb',[Item('食品召回平台材料','https://weibo.com/123')])
        with connection() as db:
            db.execute("UPDATE crawler_jobs SET status='completed',captured=1,imported=1 WHERE id=?",(jid,))

    async def model(task_id,system,prompt,maximum,*,compact_json):
        assert compact_json
        values=json.loads(prompt)
        did=values[0]['evidence'][0]['id']
        with connection() as db:
            db.execute('UPDATE tasks SET input_tokens=100,output_tokens=60 WHERE id=?',(task_id,))
        return {'summary':'巡查报告','findings':[{'text':'已采集的内容','evidence_ids':[did]}]}

    monkeypatch.setattr(patrol_work.collectors,'run_crawler',sample)
    monkeypatch.setattr(patrol_work.model_pool,'configured',lambda: True)
    monkeypatch.setattr(patrol_work,'model_call',model)
    with TestClient(app) as client:
        with connection() as db:
            db.execute("""INSERT INTO crawler_jobs(id,platform,keywords,status,created_at,max_items,output_dir,captured)
                          VALUES('prior','wb','前次','completed',?,5,'',1)""",(now(),))
        job = client.post('/api/patrol/run',json={'conditions':conditions(platforms=('wb',)),'report':True})
        run = wait_for(client,job.json()['id'],lambda d:d['status']=='completed')
        assert not config.COLLECTOR_ENABLED
        assert calls == [('wb','食品召回',5,False)]
        assert run['progress']['social']['wb']['fetched']==1
        assert run['analysis']['content']['assessed']
        assert run['report']['result']['findings'][0]['evidence_ids']
        assert run['report']['tokens']==160


def test_continuous_task_snapshots_hold_their_materials_and_stop_future_rounds(monkeypatch):
    # The feed stays running so a preview can be opened while this round is collecting.
    async def feed(_source):
        await asyncio.sleep(30)
        return []

    sent = []
    release = Event()
    async def model(task_id,system,prompt,maximum,*,compact_json):
        assert compact_json
        data=json.loads(prompt)['event_samples']
        sent.extend(e['title'] for item in data for e in item['evidence'])
        assert await asyncio.to_thread(release.wait,5)
        return {'summary':'巡查报告','findings':[{'text':'当前批次','evidence_ids':[data[0]['evidence'][0]['id']]}]}

    monkeypatch.setattr(patrol_work,'fetch_source',feed)
    monkeypatch.setattr(patrol_work.model_pool,'configured',lambda: True)
    monkeypatch.setattr(patrol_work,'model_call',model)
    with TestClient(app) as client:
        ingest('manual',[Item('南区食品召回通知','https://example.org/one'),Item('食品召回其他地区','https://example.org/two')])
        spec={**conditions(sources=('baidu',)),'custom_topics':[{'name':'南区召回','terms':['食品召回','召回通知']}],
              'keywords':['南区','召回'],'keyword_mode':'all'}
        reply=client.post('/api/patrol/plans',json=spec)
        assert reply.status_code==202
        pid,rid=reply.json()['plan_id'],reply.json()['id']
        wait_for(client,rid,lambda d:d['status']=='running')
        plan=client.get('/api/patrol').json()['plan']
        assert plan['name']=='南区召回' and plan['current']['round_number']==1
        review=client.post(f'/api/patrol/plans/{pid}/preview/report').json()
        assert review['counts']['matched']==1 and review['counts']['sources_total']==1
        ingest('manual',[Item('南区食品召回更新','https://example.org/new')])
        assert client.post(f'/api/patrol/reviews/{review["id"]}/submit').is_success
        try:
            running = wait_for(client,rid,lambda d:(d['report_review'] or {}).get('progress',{}).get('stage')=='model')
            assert running['report_review']['progress']['samples']==1
            assert running['report_review']['submitted_at'] and not running['report_review']['finished_at']
            feed = client.get('/api/workbench/activity?module=patrol&status=active').json()
            reports = [item for item in feed['items'] if item['kind']=='report']
            assert len(reports)==1 and reports[0]['details']['progress']['stage']=='model'
        finally:
            release.set()
        wait_for(client,rid,lambda d:(d['report_review'] or {}).get('status')=='completed')
        assert sent==['南区食品召回通知']
        preview=client.post(f'/api/patrol/plans/{pid}/preview/assess').json()
        assert preview['counts']['matched']==2
        assert client.post(f'/api/patrol/reviews/{preview["id"]}/submit').is_success
        result=wait_for(client,rid,lambda d:(d['assess_review'] or {}).get('status')=='completed')
        assert result['assess_review']['analysis']['content']['assessed']
        assert result['assess_review']['finished_at']
        assert result['assess_review']['progress']['stage']=='saving'
        assert result['status']=='running'
        assert client.post(f'/api/patrol/plans/{pid}/stop').is_success
        wait_for(client,rid,lambda d:d['status']=='cancelled')
        assert client.get('/api/patrol').json()['plan'] is None
        assert patrol_work.enqueue('scheduled') is None
        ingest('manual',[Item('南区食品召回另有新材料','https://example.org/after-stop')])
        stopped=client.get(f'/api/patrol/plans/{pid}').json()
        assert stopped['phase']=='stopped' and stopped['can_review']
        stopped_review=client.post(f'/api/patrol/plans/{pid}/preview/report').json()
        assert stopped_review['counts']['matched']==2
        assert client.post(f'/api/patrol/reviews/{stopped_review["id"]}/submit').status_code==202
        wait_for(client,rid,lambda d:(d['report_review'] or {}).get('status')=='completed'
                 and (d['report_review'] or {}).get('id')==stopped_review['id'])
        assert client.get(f'/api/patrol/plans/{pid}').json()['phase']=='stopped'
        assert '南区食品召回另有新材料' not in sent


def test_scheduled_rounds_keep_a_single_plan_and_increment_the_round():
    with TestClient(app) as client:
        spec={**conditions(),'custom_topics':[{'name':'召回专题','terms':['食品召回','召回通报']}]}
        first=client.post('/api/patrol/plans',json=spec).json()
        wait_for(client,first['id'],lambda d:d['status']=='completed')
        assert patrol_work.enqueue('scheduled') is None
        with connection() as db:
            db.execute("UPDATE patrol_plans SET last_run='2000-01-01T00:00:00+08:00' WHERE id=?",(first['plan_id'],))
        second=patrol_work.enqueue('scheduled')
        if second is None:
            second=client.get('/api/patrol').json()['plan']['current']
        run=wait_for(client,second['id'],lambda d:d['status']=='completed')
        assert run['round_number']==2 and run['plan_id']==first['plan_id']


def test_task_collection_removal_survives_later_rounds_and_stays_local_to_the_task():
    with TestClient(app) as client:
        _, a = ingest('manual',[Item('南区停水情况通报','https://example.org/south')])
        _, b = ingest('manual',[Item('北岸临时停水检修公告','https://example.org/north')])
        removed, retained = next(iter(a)), next(iter(b))
        spec = {**conditions(),'name':'供水巡查','keywords':['停水']}
        first = client.post('/api/patrol/plans',json=spec).json()
        pid, rid = first['plan_id'], first['id']
        wait_for(client,rid,lambda d:d['status']=='completed')
        group = client.get(f'/api/patrol/collections/{pid}').json()
        assert group['name']=='供水巡查' and group['total']==2
        assert {e['id'] for e in group['events']}=={removed,retained}
        assert client.get(f'/api/patrol/collections/{pid}?q=北岸').json()['total']==1

        preview=client.post(f'/api/patrol/plans/{pid}/preview/assess').json()
        assert client.delete(f'/api/patrol/collections/{pid}/events/{removed}').is_success
        assert client.post(f'/api/patrol/reviews/{preview["id"]}/submit').status_code==409
        assert client.get(f'/api/events/{removed}').is_success
        assert client.get(f'/api/patrol/collections/{pid}').json()['total']==1

        with connection() as db:
            db.execute("UPDATE patrol_plans SET last_run='2000-01-01T00:00:00+08:00' WHERE id=?",(pid,))
        second=patrol_work.enqueue('scheduled') or client.get('/api/patrol').json()['plan']['current']
        following=wait_for(client,second['id'],lambda d:d['status']=='completed')
        assert following['round_number']==2
        candidates=following['analysis']['content']['candidates']
        assert [event['event_id'] for event in candidates]==[retained]
        assert [event['id'] for event in client.get(f'/api/patrol/collections/{pid}').json()['events']]==[retained]
        assert client.post(f'/api/patrol/plans/{pid}/stop').is_success

        other=client.post('/api/patrol/plans',json={**spec,'name':'另一个巡查'}).json()
        wait_for(client,other['id'],lambda d:d['status']=='completed')
        collections=client.get('/api/patrol/collections').json()
        assert [(p['name'],p['event_count']) for p in collections]==[('另一个巡查',2),('供水巡查',1)]


def test_existing_rounds_backfill_their_named_collection():
    from backend.db import init_db

    with TestClient(app) as client:
        _, ids = ingest('manual',[Item('市监局食品召回公告','https://example.org/recall')])
        job=client.post('/api/patrol/plans',json={**conditions(),'name':'既有巡查'}).json()
        wait_for(client,job['id'],lambda d:d['status']=='completed')
    with connection() as db:
        db.execute('DROP TABLE patrol_plan_events')
    init_db()
    group=patrol_work.collection_events(job['plan_id'],'',1)
    assert group['name']=='既有巡查'
    assert [event['id'] for event in group['events']]==list(ids)


def test_plan_actions_use_earlier_round_evidence_and_only_stop_selected_plan(monkeypatch):
    sent=[]

    async def model(task_id,system,prompt,maximum,*,compact_json):
        materials=[doc for item in json.loads(prompt)['event_samples'] for doc in item['evidence']]
        sent.extend(doc['url'] if 'url' in doc else doc['title'] for doc in materials)
        return {'summary':'跨轮巡查报告',
                'findings':[{'text':'汇总巡查材料','evidence_ids':[doc['id'] for doc in materials]}]}

    monkeypatch.setattr(patrol_work.model_pool,'configured',lambda:True)
    monkeypatch.setattr(patrol_work,'model_call',model)
    with TestClient(app) as client:
        _, initial=ingest('manual',[Item('城区供水中断公告','https://example.org/earlier')])
        first=client.post('/api/patrol/plans',json={**conditions(),'name':'供水巡查','keywords':['供水']}).json()
        pid=first['plan_id']
        wait_for(client,first['id'],lambda d:d['status']=='completed')
        with connection() as db:
            db.execute("UPDATE documents SET collected_at='2000-01-01T00:00:00+08:00'")
        ingest('manual',[Item('高新区恢复供水说明','https://example.org/latest')])
        with connection() as db:
            db.execute("UPDATE patrol_plans SET last_run='2000-01-01T00:00:00+08:00' WHERE id=?",(pid,))
        second=patrol_work.enqueue('scheduled') or client.get(f'/api/patrol/plans/{pid}').json()['current']
        latest=wait_for(client,second['id'],lambda d:d['status']=='completed')
        assert len(latest['analysis']['content']['candidates'])==1
        another=client.post('/api/patrol/plans',json={**conditions(),'name':'其他任务','keywords':['召回']}).json()
        wait_for(client,another['id'],lambda d:d['status']=='completed')
        details=client.get(f'/api/patrol/plans/{pid}').json()
        assert details['current']['round_number']==2 and details['count']=={'events':2,'materials':2}
        preview=client.post(f'/api/patrol/plans/{pid}/preview/report').json()
        assert preview['counts']['events']==2 and preview['counts']['matched']==2
        assert client.post(f'/api/patrol/reviews/{preview["id"]}/submit').is_success
        wait_for(client,second['id'],lambda d:(d['report_review'] or {}).get('status')=='completed')
        assert set(sent)=={'城区供水中断公告','高新区恢复供水说明'}
        report=client.get(f'/api/patrol/plans/{pid}').json()['report_review']
        assert {row['url'] for row in report['citations']}=={'https://example.org/earlier','https://example.org/latest'}
        result=client.post(f'/api/patrol/collections/{pid}/events/remove',json={'event_ids':list(initial)})
        assert result.json()['removed']==1
        assert client.get(f'/api/patrol/plans/{pid}').json()['count']=={'events':1,'materials':1}
        assert client.post(f'/api/patrol/plans/{pid}/stop').is_success
        assert client.get(f'/api/patrol/plans/{pid}').json()['phase']=='stopped'
        assert client.get(f'/api/patrol/plans/{another["plan_id"]}').json()['stopped_at'] is None


def wait_for_deletion(client,pid):
    deadline=monotonic()+10
    while monotonic()<deadline:
        if client.get(f'/api/patrol/plans/{pid}').status_code==404:
            return
        sleep(.04)
    raise AssertionError('Patrol still present after deletion')


def test_delete_active_patrol_removes_its_rounds_without_affecting_another_task(monkeypatch):
    async def feed(_source):
        await asyncio.sleep(30)
        return []

    monkeypatch.setattr(patrol_work,'fetch_source',feed)
    with TestClient(app) as client:
        _,ids=ingest('manual',[Item('食品召回公告','https://example.org/food')])
        a=client.post('/api/patrol/plans',json={**conditions(sources=('baidu',)),'name':'删除这项'}).json()
        wait_for(client,a['id'],lambda d:d['analysis'] and d['status']=='running')
        b=client.post('/api/patrol/plans',json={**conditions(),'name':'继续追踪'}).json()

        assert client.delete(f'/api/patrol/plans/{a["plan_id"]}').json()['status']=='deleting'
        wait_for_deletion(client,a['plan_id'])
        wait_for(client,b['id'],lambda d:d['status']=='completed')
        assert client.get(f'/api/patrol/runs/{a["id"]}').status_code==404
        assert client.get(f'/api/events/{next(iter(ids))}').is_success
        assert client.get(f'/api/patrol/collections/{b["plan_id"]}').json()['total']==1

        assert client.delete(f'/api/patrol/plans/{b["plan_id"]}').json()['status']=='deleted'
        c=client.post('/api/patrol/plans',json={**conditions(),'name':'新任务'}).json()
        assert c['plan_id']>b['plan_id'] and c['id']>b['id']


def test_delete_patrol_after_committed_model_call_preserves_token_accounting(monkeypatch):
    from backend.agents import budget

    release=Event()

    async def model(tid,system,prompt,maximum,*,compact_json):
        doc=json.loads(prompt)['event_samples'][0]['evidence'][0]
        while not release.is_set():
            await asyncio.sleep(.03)
        with connection() as db:
            db.execute('UPDATE tasks SET input_tokens=10,output_tokens=20 WHERE id=?',(tid,))
        return {'summary':'巡查报告','findings':[{'text':'任务材料','evidence_ids':[doc['id']]}]}

    monkeypatch.setattr(patrol_work.model_pool,'configured',lambda:True)
    monkeypatch.setattr(patrol_work,'model_call',model)
    with TestClient(app) as client:
        ingest('manual',[Item('食品召回公告','https://example.org/food')])
        task=client.post('/api/patrol/plans',json={**conditions(),'name':'成报任务'}).json()
        pid=task['plan_id']
        wait_for(client,task['id'],lambda d:d['status']=='completed')
        preview=client.post(f'/api/patrol/plans/{pid}/preview/report').json()
        assert client.post(f'/api/patrol/reviews/{preview["id"]}/submit').is_success
        wait_for(client,task['id'],lambda d:(d['report_review'] or {}).get('progress',{}).get('stage')=='model')
        assert client.delete(f'/api/patrol/plans/{pid}').json()['status']=='deleting'
        release.set()
        wait_for_deletion(client,pid)
        assert budget()['used']==30
        day = client.get('/api/workbench/usage?days=7').json()['points'][-1]
        assert (day['input'],day['output'],day['removed'],day['total'])==(0,0,30,30)
        with connection() as db:
            assert db.execute('SELECT count(*) FROM patrol_reports').fetchone()[0]==0
            assert db.execute("SELECT count(*) FROM tasks WHERE kind='patrol_report'").fetchone()[0]==0


def test_matched_captures_appear_before_round_end_even_if_previously_ingested(monkeypatch):
    from threading import Event

    release=Event()
    repeated=Item('城区供水停水告示','https://example.org/repeated')

    async def feed(source):
        if source['id']=='jiemian':
            while not release.is_set():
                await asyncio.sleep(.03)
            return []
        return [repeated,Item('城区供水价格说明','https://example.org/partial')]

    async def sample(jid,platform,terms,maximum,headed):
        with connection() as db:
            db.execute('INSERT INTO sample_members(job_id,document_id) VALUES(?,?)',(jid,platform_doc))
            db.execute("UPDATE crawler_jobs SET status='completed',captured=1,imported=0 WHERE id=?",(jid,))

    monkeypatch.setattr(patrol_work,'fetch_source',feed)
    monkeypatch.setattr(patrol_work.collectors,'run_crawler',sample)
    with TestClient(app) as client:
        ingest('baidu',[repeated])
        ingest('social-wb',[Item('北岸突发停水供水调整','https://weibo.com/456')])
        with connection() as db:
            db.execute("UPDATE documents SET collected_at='2000-01-01T00:00:00+08:00'")
            platform_doc=db.execute("SELECT id FROM documents WHERE source_id='social-wb'").fetchone()[0]
            db.execute("""INSERT INTO crawler_jobs(id,platform,keywords,status,created_at,max_items,output_dir,captured)
                          VALUES('ready','wb','前次','completed',?,5,'',1)""",(now(),))
        spec={**conditions(platforms=('wb',),sources=('baidu','jiemian')),'name':'供水巡查',
              'keywords':['供水','停水'],'keyword_mode':'all'}
        job=client.post('/api/patrol/plans',json=spec).json()
        try:
            run=wait_for(client,job['id'],lambda d:bool(d['progress'].get('public')) and bool(d['progress'].get('social')))
            assert run['status']=='running'
            assert run['progress']['public']['baidu']['fetched']==2
            assert run['progress']['public']['baidu']['matched']==1
            assert run['progress']['social']['wb']['added']==0
            assert run['progress']['social']['wb']['matched']==1
            hits=client.get(f'/api/patrol/collections/{job["plan_id"]}').json()['events']
            assert {item['title'] for item in hits}=={'城区供水停水告示','北岸突发停水供水调整'}
        finally:
            release.set()
        wait_for(client,job['id'],lambda d:d['status']=='completed')


def test_paused_plan_can_assess_and_report_scope_then_resume(monkeypatch):
    incoming=[]

    async def model(task_id,system,prompt,maximum,*,compact_json):
        data=json.loads(prompt)
        incoming.append(data)
        did=data['event_samples'][0]['evidence'][0]['id']
        return {'summary':'累计巡查报告','findings':[{'text':'证据条目','evidence_ids':[did]}]}

    monkeypatch.setattr(patrol_work.model_pool,'configured',lambda:True)
    monkeypatch.setattr(patrol_work,'model_call',model)
    with TestClient(app) as client:
        for item in [
            Item('市政府公开供水政策征求意见','https://example.org/a','公开说明征求意见的时间'),
            Item('山区供水事故通报','https://example.org/b','事故已造成大面积停电。'),
            Item('讨论供水的帖子被媒体转述','https://example.org/c','报道称有人扬言要暴力攻击。'),
            Item('供水热线建议反馈','https://example.org/d','建议改善服务，反对煽动实施暴力。'),
        ]:
            ingest('manual',[item])
        job=client.post('/api/patrol/plans',json={**conditions(),'name':'供水观察','keywords':['供水']}).json()
        pid=job['plan_id']
        wait_for(client,job['id'],lambda d:d['status']=='completed')
        assert client.post(f'/api/patrol/plans/{pid}/sampling/pause').json()['status']=='paused'
        details=client.get(f'/api/patrol/plans/{pid}').json()
        assert details['phase']=='paused' and details['can_review']
        ingest('manual',[Item('北岸新增供水记录','https://example.org/new')])
        with connection() as db:
            db.execute("UPDATE patrol_plans SET last_run='2000-01-01T00:00:00+08:00' WHERE id=?",(pid,))
        assert patrol_work.enqueue('scheduled') is None

        assess=client.post(f'/api/patrol/plans/{pid}/preview/assess').json()
        assert assess['counts']['events']==4
        assert client.post(f'/api/patrol/reviews/{assess["id"]}/submit').status_code==202
        wait_for(client,job['id'],lambda d:(d['assess_review'] or {}).get('status')=='completed')
        summary=client.get(f'/api/patrol/plans/{pid}').json()['assess_review']['screening']
        assert summary['by_kind']=={'public_affairs':1,'public_order':1,'violent_rhetoric':1}
        assert summary['direct']['violent_rhetoric']==0 and summary['follow_up_events']==2
        events=client.get(f'/api/patrol/collections/{pid}').json()['events']
        quote=next(event for event in events if event['title']=='讨论供水的帖子被媒体转述')
        assert quote['screening']['violent_rhetoric']['reported_ids']
        assert quote['screening_evidence'][0]['url']=='https://example.org/c'

        report=client.post(f'/api/patrol/plans/{pid}/preview/report').json()
        assert client.post(f'/api/patrol/reviews/{report["id"]}/submit').status_code==202
        result=wait_for(client,job['id'],lambda d:(d['report_review'] or {}).get('status')=='completed')
        scope=result['report_review']['report']['result']['patrol_summary']
        assert incoming[0]['task_overview']['events']==scope['events']==4
        assert scope['materials']==4 and scope['follow_up_events']==2
        assert len(incoming)==1
        assert client.post(f'/api/patrol/plans/{pid}/sampling/resume').json()['status']=='resumed'
        second=patrol_work.enqueue('scheduled') or client.get(f'/api/patrol/plans/{pid}').json()['current']
        wait_for(client,second['id'],lambda d:d['status']=='completed')
        assert client.get(f'/api/patrol/plans/{pid}').json()['count']['events']==5


def test_pausing_collection_requeues_only_the_unfinished_sources(monkeypatch):
    fetched=[]

    async def feed(source):
        fetched.append(source['id'])
        if source['id']=='jiemian' and fetched.count('jiemian')==1:
            await asyncio.sleep(30)
        return [Item('食品召回公告',f'https://example.org/{source["id"]}')]

    monkeypatch.setattr(patrol_work,'fetch_source',feed)
    with TestClient(app) as client:
        job=client.post('/api/patrol/plans',json=conditions(sources=('baidu','jiemian'))).json()
        path=f'/api/patrol/plans/{job["plan_id"]}'
        wait_for(client,job['id'],lambda d:d['progress'].get('active_source')=='界面新闻·快讯')
        assert client.post(path+'/sampling/pause').json()['status']=='pausing'
        wait_for(client,job['id'],lambda d:d['status']=='paused')
        assert client.post(path+'/preview/assess').json()['counts']['matched']==1
        assert client.post(path+'/sampling/resume').json()['status']=='resumed'
        result=wait_for(client,job['id'],lambda d:d['status']=='completed')
        assert result['round_number']==1 and fetched==['baidu','jiemian','jiemian']
