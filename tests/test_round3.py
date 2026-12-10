import asyncio
import json
import os
from pathlib import Path
from types import SimpleNamespace
from datetime import datetime, timedelta

from fastapi.testclient import TestClient

from backend import config, collectors, patrol, patrol_work
from backend.db import connection, now, one, rows
from backend.event_graph import build_event_graph
from backend.intelligence import evidence_graph
from backend.main import app
from backend.pipeline import ingest
from backend.sources import Item
from scripts.web_records import response_records


def add_event(title, url, source='manual', content=''):
    with connection() as c:
        eid=c.execute('INSERT INTO events(title,category,keywords,first_seen,last_seen) VALUES(?,?,?,?,?)',
                      (title,'消费民生','[]',now(),now())).lastrowid
    ingest(source,[Item(title,url,content,'fulltext' if content else 'headline')],eid)
    return eid


def test_related_events_have_two_sided_evidence_not_document_satellites():
    a=add_event('华星汽车电池缺陷召回公告','https://example.org/1')
    b=add_event('华星汽车电池缺陷召回后续进展','https://example.org/2')
    graph=evidence_graph()
    assert all(n['type']=='event' for n in graph['nodes'])
    assert len(graph['links'])==1
    edge=graph['links'][0]
    assert {d['event_id'] for d in edge['evidence']}=={a,b}
    assert edge['status']=='candidate' and edge['score']<1
    assert not edge['directed']


def test_same_topic_different_cities_does_not_create_a_relation():
    add_event('杭州商场食品安全检查公告','https://example.org/1')
    add_event('郑州商场食品安全检查公告','https://example.org/2')
    assert not evidence_graph()['links']


def test_similar_buyback_announcements_by_different_companies_are_not_related():
    add_event('迎丰股份：拟6000万元回购公司股份','https://example.org/1')
    add_event('联诚精密：控股股东提议公司5000万元回购股份','https://example.org/2')
    assert not evidence_graph()['links']


def test_large_time_gap_prevents_automatic_event_link():
    a=add_event('华星汽车电池缺陷召回公告','https://example.org/1')
    b=add_event('华星汽车电池缺陷召回后续进展','https://example.org/2')
    focus=[{'id':a,'title':'华星汽车电池缺陷召回公告','category':'消费民生','score':60,'document_count':1,'latest_at':'2026-11-01T12:00:00+08:00'},
           {'id':b,'title':'华星汽车电池缺陷召回后续进展','category':'消费民生','score':60,'document_count':1,'latest_at':'2026-12-01T12:00:00+08:00'}]
    assert not build_event_graph(focus)['links']


def test_captured_duplicates_are_distinguished_from_no_results(tmp_path):
    collectors.register_platforms()
    path=tmp_path/'web_contents.json'
    path.write_text(json.dumps([{'title':'食品召回原文线索','note_url':'https://www.xiaohongshu.com/explore/'+'a'*24,'_content_kind':'headline'}]),encoding='utf-8')
    first=collectors.import_outputs('xhs',tmp_path,10,True)
    second=collectors.import_outputs('xhs',tmp_path,10,True)
    assert first['added']==1 and first['captured']==1
    assert second['added']==0 and second['captured']==1 and second['duplicates']==1
    assert one('SELECT content_kind FROM documents')['content_kind']=='headline'


def test_public_page_records_ignore_profiles_and_support_douyin_image_posts():
    posts=response_records('dy',{'data':[{'aweme_info':{'aweme_id':'12345','desc':'食品安全公开提醒','aweme_type':68,'author':{'uid':'not-imported','nickname':'not-imported'}}}]})
    assert '/note/12345' in posts[0]['aweme_url']
    assert 'author' not in posts[0] and 'uid' not in posts[0]
    assert response_records('xhs',{'data':{'items':[{'id':'123','model_type':'hot_query'}]}})==[]


def test_patrol_rejects_arbitrary_sensitive_category_configuration():
    with TestClient(app) as c:
        result=c.patch('/api/patrol',json={'enabled':True,'topics':['political_stability'],'platforms':['xhs']})
        assert result.status_code==422


def test_keyword_hit_is_only_an_unverified_lead_and_does_not_call_model():
    eid=add_event('食品召回公告待核实','https://example.org/1')
    data=patrol.inspect_materials(['food'])
    assert data['candidates'][0]['verification']['state']=='unverified'
    assert data['coverage']=={'xhs':0,'wb':0,'dy':0}
    assert not one('SELECT id FROM tasks')


def test_manual_claim_with_one_source_cannot_become_reviewed():
    eid=add_event('食品召回公告待核实','https://example.org/1',content='原文内容。'*50)
    did=one('SELECT id FROM documents')['id']
    with connection() as c:
        c.execute('INSERT INTO claims(event_id,statement,status,note,evidence_ids,updated_at) VALUES(?,?,?,?,?,?)',
                  (eid,'具体产品批次已召回','有证据支持','已经人工检查，但目前仅有一个站点的正文',json.dumps([did]),now()))
    assert patrol.verification(eid)['state']=='unverified'


def test_reviewed_claim_requires_manual_record_and_two_source_fulltexts():
    eid=add_event('食品召回公告待核实','https://example.org/1',content='原文内容。'*50)
    ingest('chinanews',[Item('召回批次原始通报','https://www.chinanews.com.cn/recall','第二站点具体正文。'*40,'fulltext')],eid)
    ids=[d['id'] for d in rows('SELECT id FROM documents')]
    with connection() as c:
        c.execute('INSERT INTO claims(event_id,statement,status,note,evidence_ids,updated_at) VALUES(?,?,?,?,?,?)',
                  (eid,'具体产品批次已召回','有证据支持','人工核对两个站点正文所列的批号及日期，均与该主张相符',json.dumps(ids),now()))
    result=patrol.verification(eid)
    assert result['state']=='reviewed' and set(result['evidence_ids'])==set(ids)
    assert result['claim']=='具体产品批次已召回'


def test_scheduled_patrol_can_queue_with_global_collector_paused():
    with connection() as c:
        c.execute('UPDATE patrol_settings SET enabled=1 WHERE id=1')
    job=patrol_work.enqueue('scheduled')
    assert job['status']=='queued' and not config.COLLECTOR_ENABLED


def test_worker_isolates_malformed_proxy_environment_and_imports_real_output(monkeypatch,tmp_path):
    collectors.register_platforms()
    monkeypatch.setenv('NO_PROXY','localhost,::1')
    monkeypatch.setenv('LLM_API_KEY','must-not-reach-crawler')
    monkeypatch.setattr(collectors,'crawler_python',lambda:Path(__file__))
    async def fake_process(*args,**kwargs):
        assert not any(k.upper().endswith('_PROXY') for k in kwargs['env'])
        assert 'LLM_API_KEY' not in kwargs['env']
        assert kwargs['env']['PYTHONIOENCODING']=='utf-8'
        folder=Path(args[args.index('--save_data_path')+1])
        (folder/'search_contents.json').write_text(json.dumps([{'title':'食品召回具体批次公告','note_url':'https://m.weibo.cn/detail/12345'}]),encoding='utf-8')
        async def wait():return 0
        return SimpleNamespace(returncode=0,wait=wait)
    monkeypatch.setattr(collectors.asyncio,'create_subprocess_exec',fake_process)
    jid=collectors.create_job('wb','食品召回',5,'mediacrawler')
    asyncio.run(collectors.run_crawler(jid,'wb','食品召回',5,headed=False))
    result=one('SELECT status,captured,imported FROM crawler_jobs WHERE id=?',(jid,))
    assert result=={'status':'completed','captured':1,'imported':1}


def test_manual_graph_link_cannot_be_confirmed_with_only_one_side():
    a=add_event('华星汽车电池缺陷召回公告','https://example.org/1')
    b=add_event('华星汽车电池召回后续进展','https://example.org/2')
    ingest('chinanews',[Item('汽车电池召回第一事件补充材料','https://example.org/3')],a)
    ids=[d['id'] for d in rows('SELECT id FROM documents WHERE event_id=?',(a,))]
    with TestClient(app) as c:
        result=c.post('/api/graph/relations',json={'source_event_id':a,'target_event_id':b,'relation':'后续回应','note':'两条材料都属于同一端，仍不应允许确认关系','evidence_ids':ids})
        assert result.status_code==422
