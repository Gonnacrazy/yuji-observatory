"""Sparse event-to-event retrieval graph. Scores are similarities, not probabilities."""
import json
import math
import re
from functools import lru_cache
from collections import Counter, defaultdict
from datetime import datetime
from difflib import SequenceMatcher
from itertools import combinations

import jieba.posseg

from .db import rows

STOP = set('中国 全国 今日 最新 相关 记者 网友 官方 表示 消息 回应 发布 宣布 通报 调查 发现 引发 关注 发生 进行 已经 目前 这个 一个 为什么 如何 今年 明年 去年 工作 发展 活动 公司 企业 集团 政府 部门 人员 视频 图文 热搜 事件 情况 社会 网传 食品 安全 服务 经济 市场 平台 公众 网络 问题 万元 亿元 股份 董事长 控股 股东 提议'.split())


def explicit_subject(title):
    match=re.match(r'^([\u4e00-\u9fffA-Za-z0-9·]{2,16})[：:]',title)
    if match and match[1] not in STOP and match[1] not in ('专家','提醒','预警','提示','速览','注意'):
        return match[1]
    return None


@lru_cache(maxsize=8192)
def features(text):
    return {w.word.lower():w.flag for w in jieba.posseg.cut(text) if len(w.word)>=2 and w.word not in STOP and not w.word.isdigit() and re.search(r'[\w\u4e00-\u9fff]',w.word) and not w.flag.startswith(('x','u','p','c','d'))}


def cosine(a,b):
    denominator=math.sqrt(sum(v*v for v in a.values())*sum(v*v for v in b.values()))
    return sum(v*b.get(k,0) for k,v in a.items())/denominator if denominator else 0


def build_event_graph(focus, limit=80, included=()):
    grouped=defaultdict(list)
    ids={e['id'] for e in focus}
    documents = []
    if ids:
        placeholders = ','.join('?' for _ in ids)
        documents = rows(f'''WITH ranked AS (
            SELECT d.id,d.event_id,d.title,substr(d.content,1,350) content,d.content_kind,d.url,
                   d.published_at,d.collected_at,s.name source_name,
                   row_number() OVER (PARTITION BY d.event_id ORDER BY d.id DESC) AS position
            FROM visible_documents d JOIN sources s ON s.id=d.source_id
            WHERE d.duplicate_of IS NULL AND d.event_id IN ({placeholders}))
            SELECT * FROM ranked WHERE position<=4 ORDER BY id DESC''',tuple(sorted(ids)))
    for d in documents:
        grouped[d['event_id']].append(d)
    titles={e['id']:features(e['title']) for e in focus}
    tokens={e['id']:features(e['title']+' '+ ' '.join(d['title']+' '+d['content'][:350] for d in grouped[e['id']])) for e in focus}
    df=Counter(k for f in tokens.values() for k in f)
    idf={k:math.log((1+len(focus))/(1+n))+1 for k,n in df.items()}
    vectors={eid:{k:idf[k]*(2 if k in titles[eid] else 1) for k in words} for eid,words in tokens.items()}
    nodes=[{'id':f'e{e["id"]}','event_id':e['id'],'name':e['title'],'type':'event','category':e['category'],'value':e['score'],
            'document_count':e['document_count'],'latest_at':e['latest_at']} for e in focus]
    node_map={n['id']:n for n in nodes}
    edges=[]

    def evidence(docs):
        return [{k:d[k] for k in ('id','event_id','title','url','source_name','content_kind','published_at','collected_at')} for d in docs]

    for a,b in combinations(focus,2):
        aid,bid=a['id'],b['id']
        subject_a,subject_b=explicit_subject(a['title']),explicit_subject(b['title'])
        if subject_a and subject_b and subject_a not in subject_b and subject_b not in subject_a:
            continue  # Similar announcements by distinct named subjects are not one story.
        if not grouped[aid] or not grouped[bid]:
            continue
        distance=abs((datetime.fromisoformat(a['latest_at'])-datetime.fromisoformat(b['latest_at'])).total_seconds())/86400
        if distance>7:
            continue
        shared=set(titles[aid])&set(titles[bid])
        proper={k for k in shared if titles[aid][k].startswith(('nr','nt','nz')) or re.search(r'[A-Za-z].*\d|\d.*[A-Za-z]',k) or len(k)>=4}
        # A single shared name, location, topic or generic keyword is insufficient.
        if len(shared)<3 or not proper and len(shared)<4:
            continue
        places_a={k for k,v in titles[aid].items() if v=='ns'}
        places_b={k for k,v in titles[bid].items() if v=='ns'}
        if places_a and places_b and not places_a&places_b:
            continue
        text_sim=cosine(vectors[aid],vectors[bid])
        title_sim=SequenceMatcher(None,a['title'],b['title']).ratio()
        score=(text_sim*.7+title_sim*.3)*(1-.04*distance)
        if score<.42 or text_sim<.32 or title_sim<.18:
            continue
        # Cite both endpoints, selecting the actual pair with most shared title terms.
        pair=max(((x,y) for x in grouped[aid] for y in grouped[bid]),
                 key=lambda ds:len(set(features(ds[0]['title']))&set(features(ds[1]['title']))))
        anchors=[k for k in sorted(shared,key=lambda k:(-idf.get(k,0),k)) if k in pair[0]['title'].lower() and k in pair[1]['title'].lower()][:6]
        if len(anchors)<3:
            continue
        edges.append({'source':f'e{aid}','target':f'e{bid}','relation':'同一议题关联候选','status':'candidate',
            'score':round(score,3),'metrics':{'text_similarity':round(text_sim,3),'title_similarity':round(title_sim,3),'days_apart':round(distance,2)},
            'anchors':anchors,'directed':False,'basis':'两端材料共同提及：'+ '、'.join(anchors)+'；结合标题/正文相似度及7天时间窗口筛选，尚未人工确认，不能据此判断因果、转发或同一事件。',
            'evidence_ids':[d['id'] for d in pair],'evidence':evidence(pair)})
    # Reviewed links are never removed by the similarity threshold/degree cap.
    reviewed=[]
    for r in rows('SELECT * FROM graph_relations WHERE enabled=1 ORDER BY id DESC LIMIT 100'):
        source,target=f'e{r["source_event_id"]}',f'e{r["target_event_id"]}'
        if source not in node_map or target not in node_map:
            continue
        evidence_ids=json.loads(r['evidence_ids'])
        docs=rows('''SELECT d.id,d.event_id,d.title,d.url,d.content_kind,d.published_at,d.collected_at,s.name source_name
          FROM visible_documents d JOIN sources s ON s.id=d.source_id WHERE d.id IN ('''+','.join('?' for _ in evidence_ids)+')',tuple(evidence_ids)) if evidence_ids else []
        if len(docs)!=len(set(evidence_ids)) or {d['event_id'] for d in docs}!={r['source_event_id'],r['target_event_id']}:
            continue  # Material regrouping can invalidate a formerly reviewed link.
        reviewed.append({'source':source,'target':target,'relation':r['relation'],'status':'reviewed','basis':r['note'],
                         'evidence_ids':evidence_ids,'evidence':evidence(docs),'relation_id':r['id'],'directed':True})
    reviewed_pairs={frozenset((e['source'],e['target'])) for e in reviewed}
    degree=Counter()
    selected=[]
    for edge in sorted(edges,key=lambda e:e['score'],reverse=True):
        if frozenset((edge['source'],edge['target'])) in reviewed_pairs or max(degree[edge['source']],degree[edge['target']])>=3:
            continue
        selected.append(edge);degree.update([edge['source'],edge['target']])
    selected+=reviewed
    connected={x for e in selected for x in (e['source'],e['target'])}
    # Retrieve broadly, then retain connected events and prominent independent events.
    manual_only = {e['id'] for e in focus if e.get('manual_only')}
    ranked = sorted(nodes,key=lambda n:(n['id'] in connected,n['value']),reverse=True)
    nodes = [n for n in ranked if n['event_id'] not in manual_only][:limit]
    shown = {n['event_id'] for n in nodes}
    extra = set(included) - shown
    nodes.extend(n for n in ranked if n['event_id'] in extra)
    node_map={n['id']:n for n in nodes}
    selected=[e for e in selected if e['source'] in node_map and e['target'] in node_map]
    neighbors=defaultdict(set)
    for edge in selected:
        neighbors[edge['source']].add(edge['target']);neighbors[edge['target']].add(edge['source'])
    remaining=set(node_map);components=[]
    while remaining:
        stack=[min(remaining)];component=[]
        while stack:
            nid=stack.pop()
            if nid not in remaining:continue
            remaining.remove(nid);component.append(nid);stack.extend(neighbors[nid]&remaining)
        components.append(component)
    components.sort(key=lambda x:len(x),reverse=True)
    for i,component in enumerate(components):
        for nid in component:
            node_map[nid]['community']=i;node_map[nid]['degree']=len(neighbors[nid])
    return {'nodes':nodes,'links':selected,'communities':len([c for c in components if len(c)>1]),'isolated_count':sum(not neighbors[n] for n in node_map),
            'method':'事件为节点；具体共同对象、文本相似度、时间窗口共同筛选，最多3条自动邻边；人工关系保留。',
            'note':'虚线是文本关联候选，分数是关联分而非准确率；实线是人工确认关系。无充分依据的事件独立展示，不强行连线。'}
