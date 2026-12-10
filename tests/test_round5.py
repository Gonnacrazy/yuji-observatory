from datetime import datetime,timedelta
import json
from fastapi.testclient import TestClient
from backend import config,collectors
from backend.agents import budget
from backend.db import TZ,connection,now,one,rows,init_db
from backend.main import app
from backend.pipeline import ingest,create_task
from backend.sources import Item
from backend.windows import Window


def make(title,url,source='manual'):
    _,ids=ingest(source,[Item(title,'https://example.org/'+url)])
    return next(iter(ids))


def confirm(h,spec):
    p=h.post('/api/manage/preview',json=spec)
    assert p.is_success,p.text
    result=p.json()
    return h.post('/api/manage/apply',json={**spec,'signature':result['signature'],'anchor':result['anchor']})


def test_display_and_archive_independent_preexisting_event_keeps_hidden_on_new_evidence():
    with TestClient(app) as h:
        old=make('旧日交通设施维护消息','old')
        recent=make('本日产品质量公告','new')
        with connection() as c:c.execute("UPDATE events SET first_seen='2024-08-01T14:05:59+08:00' WHERE id=?",(old,))
        assert h.put('/api/manage/display',json={'preset':'today'}).is_success
        assert [e['id'] for e in h.get('/api/events').json()]==[recent]
        assert h.get('/api/dashboard').json()['stats']['events']==1
        assert not one('SELECT archived_at FROM events WHERE id=?',(old,))['archived_at']
        window={'preset':'custom','start':'2024-08-01T14:05','end':'2024-08-01T14:05'}
        spec={'kind':'events','action':'archive','window':window}
        assert confirm(h,spec).json()['count']==1
        ingest('manual',[Item('旧日交通设施维护消息','https://example.org/second')])
        assert h.get(f'/api/events/{old}').status_code==404
        assert h.put('/api/manage/display',json={'preset':'all'}).is_success
        assert not any(e['id']==old for e in h.get('/api/events?include_archived=true').json())
        assert h.get('/api/manage/archives').json()['total']==1
        assert confirm(h,{**spec,'action':'restore','section':'archived'}).is_success
        assert len(h.get(f'/api/events/{old}').json()['documents'])==2


def test_counted_event_list_matches_filters_and_reports_total_beyond_last_page():
    with TestClient(app) as h:
        bus=make('地铁接驳线路最新公告','count-bus')
        school=make('学校发布秋季开学通告','count-school')
        older=make('医院门诊时间调整公告','count-old')
        with connection() as c:
            c.execute("UPDATE events SET category='公共服务',watched=1")
            c.execute("UPDATE events SET first_seen='2024-08-01T14:05:59+08:00' WHERE id=?",(older,))
        assert h.put('/api/manage/display',json={'preset':'today'}).is_success
        params={'with_total':True,'limit':1,'category':'公共服务','watched':True}
        first=h.get('/api/events',params=params).json()
        second=h.get('/api/events',params={**params,'offset':1}).json()
        assert first['total']==second['total']==2
        assert {first['items'][0]['id'],second['items'][0]['id']}=={bus,school}
        assert h.get('/api/events',params={**params,'offset':2}).json()=={'items':[],'total':2}
        assert h.get('/api/events',params={**params,'q':f'#{bus}'}).json()['total']==1
        assert isinstance(h.get('/api/events').json(),list)


def test_permanent_delete_requires_fresh_preview_cascades_and_does_not_reuse_ids_or_budget():
    with TestClient(app) as h:
        eid=make('待删除的离线演示材料','erase')
        did=one('SELECT id FROM documents')['id']
        spec={'kind':'events','action':'delete','window':{'preset':'today'}}
        assert h.post('/api/manage/apply',json=spec).status_code==409
        p=h.post('/api/manage/preview',json=spec).json()
        tid=create_task('brief',eid)
        assert h.post('/api/manage/apply',json={**spec,'signature':p['signature'],'anchor':p['anchor']}).status_code==409
        assert confirm(h,spec).status_code==409
        with connection() as c:
            c.execute("UPDATE tasks SET status='completed',input_tokens=123 WHERE id=?",(tid,))
            c.execute("INSERT INTO claims(event_id,statement,evidence_ids,updated_at) VALUES(?,?,?,?)",(eid,'具体主张',json.dumps([did]),now()))
            c.execute("INSERT INTO revisions(event_id,task_id,created_at,kind,content,evidence_ids,document_count) VALUES(?,?,?,?,?,?,1)",(eid,tid,now(),'brief','{}',json.dumps([did])))
        result=confirm(h,spec)
        assert result.is_success,result.text
        assert result.json()['related']['cl']==1 and not one('SELECT id FROM documents')
        assert not one('SELECT id FROM events') and not one('SELECT id FROM tasks') and budget()['used']==123
        assert not rows('PRAGMA foreign_key_check')
        assert ingest('manual',[Item('待删除的离线演示材料','https://example.org/erase')])[0]==0
        assert make('另一条全新材料','unique')>eid
        assert one('SELECT id FROM documents')['id']>did


def test_history_buckets_partition_all_tasks_and_manual_subset_beyond_old_limit():
    with TestClient(app) as h:
        midnight=datetime.now(TZ).replace(hour=0,minute=0,second=0,microsecond=0)
        with connection() as c:
            for n in range(112):
                stamp=(midnight-timedelta(days=[0,1,3,15,65,160,400][n%7])).isoformat()
                c.execute('INSERT INTO tasks(id,kind,status,created_at) VALUES(?,?,?,?)',(str(n),'collect' if n%2==0 else 'brief','completed',stamp))
        data=h.post('/api/history/tasks',json={'opened':['today','yesterday','week','month','quarter','year','older']}).json()
        ids=[r['id'] for g in data for r in g['items']]
        assert len(ids)==len(set(ids))==112 and all(g['count']==16 for g in data)
        assert sum(g['count'] for g in h.post('/api/history/manual',json={}).json())==56
        p={'action':'delete','kind':'manual','window':{'preset':'today'}}
        assert confirm(h,p).json()['count']==8
        assert h.get('/api/tasks/1').is_success
        assert h.get('/api/tasks/0').status_code==404


def test_presets_and_inclusive_end_minute():
    t=datetime(2026,12,2,12,34,55,tzinfo=TZ)
    for key,days in [('today',1),('3',3),('7',7),('30',30),('90',90),('180',180),('365',365)]:
        a,b=Window(preset=key).bounds(t)
        assert datetime.fromisoformat(a)==t.replace(hour=0,minute=0,second=0)-timedelta(days=days-1)
        assert datetime.fromisoformat(b)>t
    assert Window(preset='custom',start='2026-12-01T12:00',end='2026-12-01T12:00').bounds(t)[1]=='2026-12-01T12:01:00+08:00'
    with TestClient(app) as h:
        assert h.put('/api/manage/display',json={'preset':'custom','start':'2026-12-01T12:01','end':'2026-12-01T12:00'}).status_code==422


def test_sample_delete_redacts_raw_item_and_keeps_sibling_sample():
    with TestClient(app) as h:
        jid=collectors.create_job('xhs','关键词',5)
        with connection() as c:c.execute("UPDATE crawler_jobs SET status='completed' WHERE id=?",(jid,))
        folder=config.DB_PATH.parent/'crawler'/jid
        folder.mkdir(parents=True)
        raw=folder/'web_contents.json'
        captured=[{'title':'演示材料标题'+str(i),'note_url':'https://www.xiaohongshu.com/explore/'+str(i)} for i in range(2)]
        raw.write_text(json.dumps(captured),encoding='utf-8')
        collectors.import_outputs('xhs',folder,5,job_id=jid)
        did=one('SELECT min(id) id FROM documents')['id']
        r=confirm(h,{'action':'delete','kind':'samples','window':{'preset':'all'},'record_id':str(did)})
        assert r.is_success,r.text
        assert json.loads(raw.read_text('utf-8'))==captured[1:]
        assert confirm(h,{'action':'delete','kind':'jobs','window':{'preset':'all'},'record_id':jid}).is_success
        assert not raw.exists() and one('SELECT count(*) n FROM documents')['n']==1



def test_explicit_star_event_outside_recommendations_and_hidden_archive():
    with TestClient(app) as http:
        event_id=make('较早发现的地铁换乘公告','old-star')
        with connection() as c:
            c.execute("UPDATE events SET first_seen='2020-01-01T12:00:00+08:00' WHERE id=?",(event_id,))
            c.execute("UPDATE documents SET last_seen='2020-01-01T12:00:00+08:00' WHERE event_id=?",(event_id,))
        generic=make('新款智能穿戴设备发布说明','independent-star')
        auto=http.get('/api/graph').json()
        assert {n['event_id'] for n in auto['nodes']}=={generic}
        requested=http.get('/api/graph',params={'include':str(event_id)}).json()
        assert {n['event_id'] for n in requested['nodes']}=={event_id,generic}
        assert not requested['links']
        with connection() as c:
            c.execute('UPDATE events SET archived_at=? WHERE id=?',(now(),event_id))
            c.execute('UPDATE library_version SET revision=revision+1 WHERE id=1')
        fresh=http.get('/api/dashboard',params={'include':str(event_id)}).json()['graph']
        assert {n['event_id'] for n in fresh['nodes']}=={generic}
