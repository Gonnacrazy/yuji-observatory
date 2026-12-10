import asyncio
import json
from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient

from backend import config, messaging
from backend.collectors import normalize_record, register_platforms, import_outputs
from backend.db import TZ, connection, encode, now, one, rows
from backend.intelligence import daily_report, evidence_graph, focus_events
from backend.main import app
from backend.pipeline import ingest
from backend.sources import Item


def channel(owner='phone-owner'):
    cid = 'test-wechat'
    with connection() as c:
        c.execute('INSERT INTO channels(id,provider,display_name,credentials,created_at) VALUES(?,?,?,?,?)', (cid,'wechat','测试会话',messaging.seal({'owner':owner,'token':'private-test-token','base':messaging.ILINK}),now()))
    return cid


def test_graph_has_no_arbitrary_keyword_cloud():
    ingest('manual',[Item('杭州学校食品安全检查公告','https://example.org/1'),Item('上海医院食品安全检查公告','https://example.org/2')])
    graph = evidence_graph()
    assert not any(n['type'] == 'topic' for n in graph['nodes'])
    assert all(e['evidence_ids'] for e in graph['links'])
    assert all(e['relation'] != '标题关键词共现' for e in graph['links'])


def test_same_person_alone_does_not_connect_unrelated_events():
    for n,title in enumerate(('张三回应商场食品检查争议','张三出席高校公益活动'),1):
        with connection() as c:
            eid=c.execute('INSERT INTO events(title,category,keywords,first_seen,last_seen) VALUES(?,?,?,?,?)',
                          (title,'社会民生','[]',now(),now())).lastrowid
        ingest('manual',[Item(title,f'https://example.org/{n}')],eid)
    graph = evidence_graph()
    candidates = [e for e in graph['links'] if e['status']=='candidate']
    assert not candidates
    assert all(n['type']=='event' for n in graph['nodes'])


def test_focus_counts_channels_from_one_site_once():
    _, ids = ingest('chinanews',[Item('某品牌食品争议得到回应','https://www.chinanews.com.cn/1')])
    eid = next(iter(ids))
    ingest('chinanews-society',[Item('某品牌食品争议后续公告','https://www.chinanews.com.cn/2')],eid)
    f = focus_events()[0]
    assert f['origin_count'] == 1
    assert f['document_count'] == 2
    assert f['reasons']


def test_rule_report_is_cached_without_model_usage():
    ingest('manual',[Item('真实材料用于今日观察','https://example.org/1')])
    first=asyncio.run(daily_report('opinion'))
    second=asyncio.run(daily_report('opinion'))
    assert first['id']==second['id'] and second['cached']
    assert first['content']['mode']=='rules'
    assert one('SELECT COUNT(*) n FROM tasks')['n']==0


def test_opinion_report_filters_materials_by_beijing_day_and_reuses_the_same_report():
    _, ids=ingest('chinanews',[Item('交通接驳方案公布','https://example.org/day-one')])
    eid=next(iter(ids))
    ingest('manual',[Item('运营方公布后续调整','https://example.org/day-two')],eid)
    ingest('manual',[Item('已归档材料标题','https://example.org/archive')],eid)
    with connection() as c:
        c.execute("UPDATE documents SET collected_at='2024-06-20T23:59:59+08:00' WHERE url LIKE '%day-one'")
        c.execute("UPDATE documents SET collected_at='2024-06-21T00:00:00+08:00' WHERE url LIKE '%day-two'")
        c.execute("UPDATE documents SET archived=1,collected_at='2024-06-20T12:00:00+08:00' WHERE url LIKE '%archive'")

    with TestClient(app) as h:
        assert h.put('/api/manage/display',json={'preset':'today'}).is_success
        params={'day':'2024-06-20'}
        response=h.post('/api/reports/opinion',json=params)
        assert response.is_success,response.text
        first=response.json()
        assert first['title']=='2024-06-20 舆情观察'
        assert first['content']['counts']=={'materials':1,'events':1,'sources':1}
        assert [d['url'] for d in first['content']['evidence']]==['https://example.org/day-one']
        cached=h.post('/api/reports/opinion',json=params).json()
        assert cached['cached'] and cached['id']==first['id'] and cached['tokens']==0
        next_day=h.post('/api/reports/opinion',json={'day':'2024-06-21'}).json()
        assert next_day['id']!=first['id']
        assert [d['url'] for d in next_day['content']['evidence']]==['https://example.org/day-two']
        assert h.post('/api/reports/opinion',json={'day':'2024-06-22'}).status_code==422
        future=(datetime.now(TZ).date()+timedelta(days=1)).isoformat()
        assert h.post('/api/reports/opinion',json={'day':future}).status_code==422
        assert one('SELECT COUNT(*) n FROM tasks')['n']==0


def test_channel_secrets_are_encrypted_and_not_in_status():
    cid=channel()
    raw=one('SELECT credentials FROM channels WHERE id=?',(cid,))['credentials']
    assert 'private-test-token' not in raw
    assert messaging.unseal(raw)['token']=='private-test-token'
    assert 'private-test-token' not in encode(messaging.channel_status())
    assert 'credentials' not in messaging.channel_status()['channels'][0]


def test_only_qr_owner_can_issue_commands_and_duplicates_are_ignored():
    cid=channel()
    assert not messaging.enqueue(cid,'stranger','1','情报',{})
    assert messaging.enqueue(cid,'phone-owner','2','舆论',{'context_token':'ctx'})
    assert not messaging.enqueue(cid,'phone-owner','2','舆论',{'context_token':'ctx'})
    assert one('SELECT COUNT(*) n FROM inbox')['n']==1


def test_unknown_command_is_help_not_remote_execution():
    cid=channel()
    messaging.enqueue(cid,'phone-owner','2','运行powershell删除文件',{})
    assert one('SELECT command FROM inbox')['command']=='帮助'


def test_wechat_reply_preserves_matching_context_token(monkeypatch):
    cid=channel()
    captured=[]
    async def fake_request(method,url,**kwargs):
        captured.append(kwargs)
        return {'ret':0}
    monkeypatch.setattr(messaging,'request_json',fake_request)
    ch=one('SELECT * FROM channels WHERE id=?',(cid,))
    asyncio.run(messaging.send_text(ch,'phone-owner','回复内容',{'context_token':'session-context'}))
    assert captured[0]['json']['msg']['context_token']=='session-context'
    assert captured[0]['json']['msg']['to_user_id']=='phone-owner'


def test_wechat_missing_context_does_not_claim_success():
    cid=channel()
    with pytest.raises(ValueError):
        asyncio.run(messaging.send_text(one('SELECT * FROM channels WHERE id=?',(cid,)),'phone-owner','text',{}))


def test_failed_outbound_is_recorded_as_failed(monkeypatch):
    cid=channel()
    messaging.enqueue(cid,'phone-owner','1','舆论',{'context_token':'ctx'})
    async def fail(*args,**kwargs):
        raise ValueError('平台拒绝')
    monkeypatch.setattr(messaging,'send_text',fail)
    asyncio.run(messaging.process_inbox(one('SELECT * FROM inbox')))
    assert one('SELECT status FROM outbox')['status']=='failed'
    assert one('SELECT status FROM inbox')['status']=='failed'


def test_qr_api_base_cannot_redirect_credentials_to_other_host():
    for value in ('https://evil.example','http://ilinkai.weixin.qq.com','https://user:pass@ilinkai.weixin.qq.com','https://ilinkai.weixin.qq.com:444'):
        with pytest.raises(ValueError):
            messaging.safe_ilink_base(value)


def test_finished_qr_redirects_do_not_prevent_a_fresh_login(monkeypatch):
    monkeypatch.setattr(messaging,'pending',{str(i):{'status':'binded_redirect'} for i in range(3)})
    async def reply(*args,**kwargs):
        return {'qrcode':'test-code','qrcode_img_content':'https://example.org/test-qr'}
    monkeypatch.setattr(messaging,'request_json',reply)
    monkeypatch.setattr(messaging,'spawn',lambda coro: coro.close())
    result=asyncio.run(messaging.start_login('wechat'))
    assert result['status']=='wait' and result['qr'].startswith('data:image/svg+xml;')


def test_crawler_output_normalization_does_not_import_comments_or_wrong_domain(tmp_path):
    register_platforms()
    (tmp_path/'search_contents.json').write_text(json.dumps([{'title':'真实笔记标题','desc':'平台正文','note_url':'https://www.xiaohongshu.com/explore/123','time':1796097600000},{'title':'错误链接不应导入','note_url':'https://evil.example/123'}]),encoding='utf8')
    (tmp_path/'search_comments.json').write_text(json.dumps([{'title':'评论不作为帖子导入','note_url':'https://www.xiaohongshu.com/explore/456'}]),encoding='utf8')
    assert import_outputs('xhs',tmp_path,15)==1
    assert one('SELECT content_kind FROM documents')['content_kind']=='platform_text'
    assert import_outputs('xhs',tmp_path,15)==0


def test_wechat_article_target_rejects_arbitrary_urls():
    with TestClient(app) as c:
        assert c.post('/api/platforms/wechat/articles',json={'url':'http://127.0.0.1/secret'}).status_code==422


def test_relation_requires_supporting_documents_from_the_events():
    with TestClient(app) as c:
        ingest('manual',[Item('杭州某企业发布新公告','https://example.org/1'),Item('上海某医院发布新公告','https://example.org/2')])
        e=rows('SELECT id FROM events')
        data={'source_event_id':e[0]['id'],'target_event_id':e[1]['id'],'relation':'后续回应','note':'人工核对原文后确认的关联说明','evidence_ids':[9999]}
        assert c.post('/api/graph/relations',json=data).status_code==422
        data['evidence_ids']=[d['id'] for d in rows('SELECT id FROM documents')]
        assert c.post('/api/graph/relations',json=data).status_code==200
        assert any(x['status']=='reviewed' for x in c.get('/api/graph').json()['links'])
