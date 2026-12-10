import json
from fastapi.testclient import TestClient
from backend import collectors, patrol
from backend.db import now, one
from backend.main import app
from backend.pipeline import ingest, event_list
from backend.sources import Item
from backend.triage import corroborated_impact, classify_material, impact_level


def confirmed(http,kind,rid):
    spec={'kind':kind,'action':'delete','record_id':str(rid),'window':{'preset':'all'}}
    p=http.post('/api/manage/preview',json=spec).json()
    return http.post('/api/manage/apply',json={**spec,'anchor':p['anchor'],'signature':p['signature']})


def test_library_search_and_legacy_reversible_hierarchy():
    with TestClient(app) as http:
        _, ids=ingest('social-xhs',[Item('居民反映供水变化','https://example.org/a','公开举报材料，涉及管道检修','platform_text',raw_heat='赞 12')])
        eid=ids.pop()
        sample=http.get('/api/samples',params={'q':'管道','platform':'xhs'}).json()
        assert sample['total']==1 and sample['items'][0]['raw_heat']=='赞 12'
        did=sample['items'][0]['id']
        assert event_list('管道')[0]['id']==eid
        assert event_list('#'+str(eid))[0]['id']==eid
        assert http.delete(f'/api/library/samples/{did}').status_code==428
        from backend.db import connection
        with connection() as c:
            c.execute('UPDATE documents SET deleted_at=? WHERE id=?',(now(),did))
            c.execute('UPDATE events SET deleted_at=? WHERE id=?',(now(),eid))
        assert http.get(f'/api/events/{eid}').status_code==404
        assert http.post(f'/api/library/samples/{did}/restore').status_code==409
        assert http.get('/api/samples').json()['total']==0
        assert http.post(f'/api/library/events/{eid}/restore').is_success
        assert http.get('/api/samples').json()['total']==0
        assert http.post(f'/api/library/samples/{did}/restore').is_success
        assert http.get('/api/samples').json()['total']==1
        assert http.get('/api/library/trash').json()==[]


def test_job_query_heat_link_and_separate_deletion(tmp_path):
    with TestClient(app) as http:
        jid=collectors.create_job('xhs','检修',5)
        assert confirmed(http,'jobs',jid).status_code==409
        from backend.db import connection
        with connection() as c:c.execute("UPDATE crawler_jobs SET status='completed' WHERE id=?",(jid,))
        (tmp_path/'results.json').write_text(json.dumps([{'title':'设施维修提醒','note_url':'https://www.xiaohongshu.com/explore/123','liked_count':0,'comment_count':'1.2万'}]),encoding='utf-8')
        collectors.import_outputs('xhs',tmp_path,5,job_id=jid)
        item=http.get('/api/samples',params={'q':'检修','job':jid}).json()['items'][0]
        assert item['raw_heat']=='赞 0 · 评论 1.2万'
        assert http.get('/api/platforms?q=小红书').json()['job_total']==1
        assert confirmed(http,'jobs',jid).is_success
        assert http.get('/api/platforms').json()['job_total']==0
        assert http.get('/api/samples').json()['total']==1
        assert http.post(f'/api/library/jobs/{jid}/restore').status_code==404


def test_polling_keyword_without_evidence_keeps_unknown_and_links():
    from time import monotonic, sleep
    with TestClient(app) as http:
        ingest('social-wb',[Item('群众举报物业维修问题','https://weibo.com/post/test','',rank=1,raw_heat='52980')])
        assert {'信访','举报'} <= set(http.get('/api/patrol').json()['settings']['keywords'])
        r=http.patch('/api/patrol',json={'topics':[],'keywords':['举报'],'platforms':['wb'],'enabled':False})
        assert r.is_success
        job=http.post('/api/patrol/run').json()
        deadline=monotonic()+8
        while monotonic()<deadline:
            detail=http.get(f"/api/patrol/runs/{job['id']}").json()
            if detail['status'] in ('completed','partial'):
                break
            sleep(.05)
        assert detail['status']=='partial'
        result=detail['analysis']['content']
        c=result['candidates'][0]
        assert c['hits']==['举报'] and c['impact']['label']=='待研判'
        assert c['evidence'][0]['rank']==1 and c['evidence'][0]['raw_heat']=='52980'
        assert not one('SELECT id FROM crawler_jobs') and not one('SELECT id FROM tasks')
        assert confirmed(http,'events',c['event_id']).is_success
        assert not http.get('/api/patrol').json()['latest']['content']['candidates']


def test_only_specific_corroborated_harm_gets_automatic_grade():
    first={'id':1,'source_id':'xinhua','content_kind':'fulltext','url':'https://demo.gov.cn/r','content':'应急通报确认已造成大面积停电。'+'逐项说明供电影响和哪些地区需要抢修。'*10}
    second={'id':2,'source_id':'chinanews','content_kind':'fulltext','url':'https://example.org/news','content':'据记者现场核实，此次事故已造成大面积停电。'+'医院启用备用发电系统，供电部门正在检查设备。'*10}
    assert corroborated_impact([first,second])['label']=='严重'
    assert not corroborated_impact([first,{**second,'content':first['content']}])
    assert not corroborated_impact([first,{**second,'content':'系演练，未造成大面积停电。'+'甲乙丙丁'*30}])
    assert impact_level({'state':'reviewed','verdict':'有证据反驳','claim':'已造成大面积停电'})['label']=='待研判'


def test_intelligence_selection_does_not_follow_hot_rank_or_generate_automatically():
    with TestClient(app) as http:
        ingest('manual',[Item('热播剧引起讨论','https://example.org/1',rank=1)])
        for i,title in enumerate(['新型木马感染数万终端','医院系统发生勒索攻击导致停诊']):
            ingest('manual',[Item(title,'https://example.org/story'+str(i))])
        items=http.get('/api/intelligence').json()
        assert len(items)==2 and not one('SELECT id FROM daily_reports')
        picked=items[0]
        assert http.patch('/api/intelligence/'+str(picked['id'])+'/flag',json={'enabled':True}).is_success
        assert http.get('/api/dashboard').json()['stats']['intel_flags']==1
        assert http.post('/api/intelligence/'+str(picked['id'])+'/read',json={'document_id':picked['latest_document']}).is_success
        assert http.get('/api/dashboard').json()['stats']['intel_flags']==0
        ingest('manual',[Item('补充影响通报','https://example.org/update')],picked['id'])
        assert http.get('/api/dashboard').json()['stats']['intel_flags']==1
        report=http.post('/api/reports/intelligence',json={'event_ids':[picked['id']]}).json()
        assert report['content']['event_ids']==[picked['id']]
        assert {d['id'] for d in report['content']['evidence']}==set(picked['evidence_ids'])
        assert not http.get('/api/reports?kind=opinion').json()
        assert http.post('/api/reports/intelligence',json={'event_ids':[99999]}).status_code==422
        assert not classify_material('全国网络安全宣传周发布木马防范指南','')

