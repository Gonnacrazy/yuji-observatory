"""Opt-in public safety topic patrol. No political labels or person profiling."""
import json
from datetime import datetime, timedelta

from .db import TZ, connection, one, rows
from .intelligence import origin
from .research import evidence_groups, original_credit
from .triage import impact_level, corroborated_impact
from . import patrol_screening

TOPICS={
 'petition':{'name':'公开信访事项','search':'信访','terms':['信访']},
 'complaint':{'name':'公开举报事项','search':'举报','terms':['举报']},
 'food':{'name':'食品召回与消费安全','search':'食品召回','terms':['食品召回','食物中毒','不合格食品','食品安全']},
 'fraud':{'name':'消费诈骗与反诈提醒','search':'消费诈骗','terms':['电信诈骗','消费诈骗','刷单诈骗','虚假退款','反诈提醒']},
 'weather':{'name':'灾害预警与救援信息','search':'灾害预警','terms':['暴雨预警','台风预警','灾害预警','应急救援','地震谣言']},
 'recall':{'name':'产品召回与缺陷公告','search':'产品召回','terms':['产品召回','缺陷产品','汽车召回','召回公告']},
}
EVIDENCE_FIELDS = ('id','title','url','source_name','content_kind','collected_at','last_seen','rank','raw_heat')
DOC_FIELDS = '''d.id,d.event_id,d.title,d.content,d.url,d.source_id,d.content_kind,
                d.collected_at,d.raw_heat,d.rank,d.last_seen,s.name source_name'''


def settings():
    row=one('SELECT * FROM patrol_settings WHERE id=1')
    return {**row, **{key: json.loads(row[key]) for key in ('topics','platforms','keywords','source_ids','custom_topics')}}


def verification(event_id):
    # A confidence claim must not come from the model's self-rating or a keyword.
    for claim in rows("SELECT * FROM claims WHERE event_id=? AND origin='manual' AND status IN ('有证据支持','有证据反驳') ORDER BY id DESC",(event_id,)):
        ids=set(json.loads(claim['evidence_ids']))
        docs=[d for d in rows("SELECT id,url,title,published_at,collected_at,content_kind,content FROM visible_documents WHERE event_id=? AND duplicate_of IS NULL AND archived=0",(event_id,)) if d['id'] in ids]
        full=[d for d in docs if d['content_kind']=='fulltext' and len(d['content'])>=100]
        if len(full)>=2 and len(evidence_groups(full))>=2 and len({original_credit(d) or origin(d['url']) for d in full})>=2 and len(claim['note'])>=12:
            return {'state':'reviewed','label':'人工复核证据齐备','claim_id':claim['id'],'claim':claim['statement'],'verdict':claim['status'],
                    'evidence_ids':[d['id'] for d in full],'note':'仅表示该具体主张经人工记录且有跨站正文；转载可能相关，不是统计准确率，也不推广到整条帖子。'}
    return {'state':'unverified','label':'待人工核实','note':'关键词只用于发现线索。尚无满足条件的人工复核及跨站正文，不能声称高置信或认定谣言。'}


def inspect_materials(topic_ids, keywords=(), platforms=('xhs','wb','dy'), *, assess=True,
                      custom_topics=(), keyword_mode='any', plan_id=None, limit=30, document_ids=None):
    if document_ids is None:
        condition='d.collected_at>?'
        bounds=(datetime.now(TZ)-timedelta(days=1)).isoformat()
    else:
        condition='d.id IN (SELECT value FROM json_each(?))'
        bounds=json.dumps(sorted(document_ids))
    documents=rows(f'''SELECT {DOC_FIELDS} FROM visible_documents d JOIN sources s ON s.id=d.source_id
      WHERE d.archived=0 AND d.duplicate_of IS NULL AND {condition}
      AND NOT EXISTS (SELECT 1 FROM patrol_plan_events m WHERE m.plan_id=? AND m.event_id=d.event_id
                      AND m.removed_at IS NOT NULL) ORDER BY d.id DESC LIMIT 3000''',(bounds,plan_id))
    if document_ids is None:
        documents=[d for d in documents if d['source_id'] not in ('social-xhs','social-wb','social-dy') or d['source_id'][7:] in platforms]
    candidates={}
    matched_docs={}
    coverage={p:0 for p in ('xhs','wb','dy')}
    topics = [TOPICS[t] for t in topic_ids] + list(custom_topics)
    for d in documents:
        for p in coverage:
            if d['source_id']=='social-'+p:coverage[p]+=1
        text=(d['title']+' '+d['content'][:2000]).casefold()
        keyword_hits = [word for word in keywords if word.casefold() in text]
        if keyword_mode=='all' and len(keyword_hits)!=len(keywords):
            continue
        matches = [topic['name'] for topic in topics if any(word.casefold() in text for word in topic['terms'])]
        hits=list(dict.fromkeys([word for topic in topics for word in topic['terms'] if word.casefold() in text]+keyword_hits))
        if not hits:continue
        eid=d['event_id']
        if eid not in candidates:
            candidates[eid]={'event_id':eid,'title':d['title'],'topics':[],'hits':[],'evidence':[],
                             'verification':{'state':'pending','label':'未研判'},
                             'priority':'优先核对' if d['content_kind']=='fulltext' else '补充正文'}
        matched_docs.setdefault(eid,[]).append(d)
        c=candidates[eid];c['topics']=list(dict.fromkeys(c['topics']+matches))
        c['hits']=list(dict.fromkeys(c['hits']+hits))
        if len(c['evidence'])<5:c['evidence'].append({k:d[k] for k in EVIDENCE_FIELDS})
    result=list(candidates.values())
    for candidate in result:
        matched=matched_docs[candidate['event_id']]
        candidate['matched_ids']=[d['id'] for d in matched]
        if assess:
            assess_candidate(candidate, matched)
    order_candidates(result)
    return {'candidates':result[:limit],'coverage':coverage,'examined':len(documents),'assessed':assess,
            'method':'公开材料主题发现，按事件整理，零模型Token。未核实线索保持待核实；不做人员画像或政治立场判断。',
            'limits':['不保证高置信；人工复核必须针对具体主张，且保留至少两站点正文及说明。','平台最近24小时材料为0即表示未覆盖，不能得出该平台没有风险。','仅分析已取得的文字与标题；未做视频语音识别、画面识别或图片OCR。']}


def assess_candidate(candidate, documents):
    check = verification(candidate['event_id'])
    impact = impact_level(check)
    if impact['label']=='待研判' and check['state']!='reviewed':
        impact = corroborated_impact(documents) or impact
    candidate.update(verification=check, impact=impact)
    listed = {d['id'] for d in candidate['evidence']}
    for doc in documents:
        if doc['id'] in impact.get('evidence_ids', []) and doc['id'] not in listed:
            candidate['evidence'].append({k: doc[k] for k in EVIDENCE_FIELDS})


def order_candidates(candidates):
    rank = {'严重':3,'一般':2,'常规':1}
    candidates.sort(key=lambda c: (rank.get(c.get('impact',{}).get('label'),0),len(c['evidence'])),reverse=True)


def assess_report(content, on_progress=None):
    ids = {did for c in content['candidates'] for did in c.get('matched_ids', [])}
    total = len(content['candidates'])
    if ids:
        docs = rows(f'''SELECT {DOC_FIELDS} FROM visible_documents d JOIN sources s ON s.id=d.source_id
                     WHERE d.id IN (SELECT value FROM json_each(?))''', (json.dumps(list(ids)),))
        by_id = {d['id']:d for d in docs}
        for done, candidate in enumerate(content['candidates'], start=1):
            matched = [by_id[did] for did in candidate['matched_ids']
                       if did in by_id and by_id[did]['event_id']==candidate['event_id']]
            candidate['matched_ids'] = [doc['id'] for doc in matched]
            assess_candidate(candidate, matched)
            if content.get('scope')=='plan':
                candidate['screening']=patrol_screening.scan(matched)
                cited=patrol_screening.evidence_ids(candidate)
                listed={doc['id'] for doc in candidate['evidence']}
                candidate['evidence'].extend({key:doc[key] for key in EVIDENCE_FIELDS}
                                             for doc in matched if doc['id'] in cited-listed)
            if on_progress:
                on_progress(done, total)
    order_candidates(content['candidates'])
    return {**content, 'assessed': True}


def removed_event_ids(db, plan_id):
    return {row[0] for row in db.execute(
        'SELECT event_id FROM patrol_plan_events WHERE plan_id=? AND removed_at IS NOT NULL',(plan_id,)
    )} if plan_id is not None else set()


def read_analysis(analysis_id=None, *, plan_id=None):
    latest = (one('SELECT * FROM patrol_reports WHERE id=?', (analysis_id,)) if analysis_id is not None
              else one('''SELECT a.*,r.plan_id FROM patrol_reports a LEFT JOIN patrol_runs r ON r.analysis_id=a.id
                          WHERE NOT EXISTS(SELECT 1 FROM patrol_reviews s WHERE s.analysis_id=a.id)
                          ORDER BY a.id DESC LIMIT 1'''))
    if latest:
        with connection() as db:
            removed=removed_event_ids(db,plan_id if plan_id is not None else latest.pop('plan_id',None))
        content=json.loads(latest['content'])
        candidates=[item for item in content.get('candidates',[]) if item['event_id'] not in removed]
        ids={doc['id'] for item in candidates for doc in item['evidence']}
        ids.update(i for item in candidates for i in item.get('verification',{}).get('evidence_ids',[]))
        if content.get('scope')=='plan':
            ids.update(i for item in candidates for i in item.get('matched_ids',[]))
        visible={r['id']:r['event_id'] for r in rows(
            'SELECT id,event_id FROM visible_documents WHERE id IN (SELECT value FROM json_each(?))',
            (json.dumps(list(ids)),),
        )} if ids else {}
        for item in candidates:
            item['evidence']=[doc for doc in item['evidence'] if visible.get(doc['id'])==item['event_id']]
            if content.get('scope')=='plan':
                item['matched_ids']=[i for i in item.get('matched_ids',[]) if visible.get(i)==item['event_id']]
                for key,hit in list(item.get('screening',{}).items()):
                    for state in ('direct_ids','reported_ids'):
                        hit[state]=[i for i in hit[state] if visible.get(i)==item['event_id']]
                    if not (hit['direct_ids'] or hit['reported_ids']):
                        del item['screening'][key]
            proof=item['verification'].get('evidence_ids',[])+item.get('impact',{}).get('evidence_ids',[])
            if any(visible.get(i)!=item['event_id'] for i in proof):
                item['verification']=verification(item['event_id'])
                item['impact']=impact_level(item['verification'])
        content['candidates']=[item for item in candidates if item['evidence']]
        latest={**latest,'content':content}
    return latest
