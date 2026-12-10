"""Research views: scope, source gaps, evidence grouping and alert semantics."""
from datetime import datetime,timedelta

from fastapi.testclient import TestClient
from backend import collectors,config,situation_analysis
from backend.db import TZ,connection,now
from backend.main import app
from backend.pipeline import ingest
from backend.sources import Item


def add(source,title,path,*,published=None,content='',event_id=None):
    added,ids=ingest(source,[Item(title,'https://example.org/'+path,content,'fulltext' if content else 'headline',published)],event_id)
    assert added==1
    return next(iter(ids))


def test_theme_uses_selected_scope_and_requires_events_to_be_visible():
    with TestClient(app) as h:
        target=add('chinanews','地铁站停运和接驳交通公告','metro')
        older=add('chinanews','医院停车区临时调整公告','hospital')
        add('chinanews','股票市场季度交易统计数据','market')
        with connection() as c:
            c.execute("UPDATE events SET first_seen='2024-01-01T00:00:00+08:00' WHERE id=?",(older,))
        params={'theme':'公共服务','window':{'preset':'today'},'q':'地铁','include':[older]}
        r=h.post('/api/observatory/theme',json=params)
        assert r.is_success,r.text
        assert {n['event_id'] for n in r.json()['nodes']}=={target}
        assert r.json()['scope_total']==1
        found=h.post('/api/observatory/theme/events',json={**params,'search':f'#{target}'}).json()
        assert [x['id'] for x in found]==[target]


def test_catalog_counts_pages_and_manually_plots_historical_events():
    with TestClient(app) as h:
        with connection() as c:
            events = [
                (i, f'公交运行记录 {i}', '公共服务', '[]',
                 '2024-01-05T12:00:00+08:00', '2024-01-05T12:00:00+08:00')
                for i in range(1,15)
            ]
            c.executemany('INSERT INTO events(id,title,category,keywords,first_seen,last_seen) VALUES(?,?,?,?,?,?)', events)
        for i in range(1,15):
            add('manual',f'公交运行记录 {i}',f'bus-{i}',event_id=i)
        window = {'preset':'custom','start':'2024-01-05T00:00','end':'2024-01-05T12:00'}
        request = {'theme':'公共服务','window':window,'search':'公交'}
        first = h.post('/api/observatory/theme/events/page',json=request).json()
        second = h.post('/api/observatory/theme/events/page',json={**request,'offset':12}).json()
        assert first['total']==second['total']==14
        assert [r['id'] for r in second['items']]==[2,1]
        graph = h.post('/api/observatory/theme',json={'theme':'公共服务','window':{'preset':'today'},'include':[1,2]}).json()
        assert graph['scope_total']==0 and {n['event_id'] for n in graph['nodes']}=={1,2}


def test_situation_connects_time_and_theme_to_records():
    with TestClient(app) as h:
        latest = add('chinanews','公交接驳调整通告','situation-bus')
        other = add('manual','股票市场季度数据发布','situation-stock')
        with connection() as c:
            c.execute("UPDATE events SET category='公共服务' WHERE id=?",(latest,))
            c.execute("UPDATE events SET category='经济观察' WHERE id=?",(other,))
            old = datetime.now(TZ)-timedelta(hours=4)
            c.execute('UPDATE documents SET collected_at=? WHERE event_id=?',(old.isoformat(),other))
        response = h.get('/api/observatory/situation?hours=24')
        assert response.is_success,response.text
        snapshot = response.json()
        assert len(snapshot['buckets'])==24
        assert snapshot['focus']['materials']==2
        focus_id = snapshot['buckets'][-1]['id']
        filtered = h.get('/api/observatory/situation',params={
            'hours':24,'bucket':focus_id,'theme':'公共服务',
        }).json()
        assert filtered['focus']['events']==1
        assert filtered['focus']['events_list'][0]['id']==latest
        assert filtered['focus']['source_list'][0]['materials']==1
        empty = h.get('/api/observatory/situation',params={'bucket':focus_id,'theme':'经济观察'}).json()
        assert empty['focus']['materials']==0


def test_situation_brief_reuses_evidence_and_limits_daily_calls(monkeypatch):
    from time import sleep

    monkeypatch.setattr(config,'LLM_KEY','test')
    monkeypatch.setattr(config,'LLM_MODEL','test')
    monkeypatch.setattr(config,'LLM_BASE','https://example.org')
    calls = []

    async def mock_model(task_id, system, prompt, max_output, *, compact_json):
        import json
        evidence = json.loads(prompt)
        calls.append((task_id,max_output))
        assert compact_json
        return {'summary':'发现接驳调整公告','findings':[{'text':'来源发布接驳调整公告','evidence_ids':[evidence[0]['id']]}]}

    monkeypatch.setattr(situation_analysis,'model_call',mock_model)
    with TestClient(app) as h:
        add('chinanews','公交接驳安排调整公告','brief-example')
        response = h.post('/api/observatory/situation/brief',json={'hours':24})
        assert response.is_success,response.text
        for _ in range(40):
            snapshot = h.get('/api/observatory/situation').json()
            if snapshot['brief']['status']=='completed':
                break
            sleep(.02)
        assert snapshot['brief']['content']['summary']=='发现接驳调整公告'
        assert h.post('/api/observatory/situation/brief',json={'hours':24}).json()['id']==response.json()['id']
        assert h.post('/api/observatory/situation/brief',json={'hours':72}).status_code==429
        assert len(calls)==1 and calls[0][1]<=650


def test_platform_compare_keeps_missing_distinct_from_successful_zero_and_keeps_source_rank():
    with TestClient(app) as h:
        collectors.register_platforms()
        stamp=(datetime.now(TZ)-timedelta(days=1)).isoformat()
        eid=add('social-xhs','城市交通通报核对材料','rail',published=stamp)
        with connection() as c:
            c.execute("INSERT INTO crawler_jobs(id,platform,keywords,status,created_at,max_items,output_dir) VALUES('wbsample','wb','交通','completed',?,5,'')",(stamp,))
        r=h.post('/api/observatory/compare',json={'event_id':eid,'window':{'preset':'3'}})
        assert r.is_success,r.text
        data=r.json()
        panels={p['id']:p for p in data['panels']}
        index=data['buckets'].index(stamp[:10])
        assert panels['social-xhs']['values'][index]==1
        assert panels['social-wb']['values'][index]==0 and panels['weibo']['values'][index] is None
        assert panels['social-dy']['coverage']=='未覆盖'


def test_timeline_groups_same_release_and_preserves_changed_figures():
    with TestClient(app) as h:
        eid=add('chinanews','运营方通报地铁站2处出入口关闭','station-a',content='来源：城市运营中心\n运营方公布影响范围。')
        add('xinhua','运营方通报地铁站2处出入口关闭','station-b',content='来源：城市运营中心\n第二站点转载。',event_id=eid)
        add('chinanews','运营方通报地铁站3处出入口关闭','station-c',event_id=eid)
        detail=h.get(f'/api/events/{eid}').json()
        stages=detail['research']['milestones']
        assert sorted(len(s['documents']) for s in stages)==[1,2]
        assert all(d['credit']=='城市运营中心' for d in next(s for s in stages if len(s['documents'])==2)['documents'])
        assert detail['research']['missing_publication']==2


def test_intel_update_ignores_copy_and_reports_claim_change():
    with TestClient(app) as h:
        eid=add('manual','新型木马感染数万终端','threat')
        add('chinanews','研究机构通报此次事件处置进展','statement-a',event_id=eid)
        assert h.patch(f'/api/intelligence/{eid}/flag',json={'enabled':True}).is_success
        first=h.get('/api/intelligence').json()[0]
        assert first['unread']
        assert h.post(f'/api/intelligence/{eid}/read',json={'document_id':first['latest_document'],'claim_id':0}).is_success
        add('xinhua','研究机构通报此次事件处置进展','statement-copy',event_id=eid)
        assert h.get('/api/intelligence').json()[0]['unread'] is False
        docs=h.get(f'/api/events/{eid}').json()['documents']
        payload={'statement':'具体受影响终端达到数万','status':'待核验','evidence_ids':[docs[0]['id']]}
        claim=h.post(f'/api/events/{eid}/claims',json=payload).json()['id']
        assert h.patch(f'/api/claims/{claim}',json={**payload,'status':'有证据支持'}).is_success
        updated=h.get('/api/intelligence').json()[0]
        assert updated['unread'] and '核验状态更新' in updated['update_labels']
        assert h.get('/api/dashboard').json()['stats']['intel_flags']==1
