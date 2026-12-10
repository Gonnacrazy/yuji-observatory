"""Evidence organization for the event workspace."""
import re
from collections import Counter
from difflib import SequenceMatcher

from .pipeline import canonical_url

UPDATE_TYPES = [
    ('更正与辟谣', ('不实', '辟谣', '更正', '澄清', '撤回')),
    ('恢复与处置', ('恢复', '修复', '召回', '已办结', '处置', '暂停服务', '紧急转移')),
    ('调查进展', ('调查', '排查', '立案', '进展', '通报详情')),
    ('原文回应线索', ('公告', '通报', '回应', '声明', '发布会')),
]
FRAMES = [
    ('发生经过', ('现场', '发生', '事发', '当时', '经过')),
    ('影响范围', ('涉及', '影响', '范围', '受损', '覆盖', '停运')),
    ('原因与责任', ('原因', '责任', '故障', '调查', '所致')),
    ('回应与处置', ('通报', '回应', '处置', '修复', '恢复', '召回', '辟谣')),
    ('诉求与建议', ('诉求', '建议', '投诉', '索赔', '退票', '希望')),
]
ATTRIBUTION = re.compile(r'(?:^|[\n　 ])(?:稿件来源|新闻来源|本文来源|来源)[：:]\s*([^\n　：:，。；;<>]{2,26})')
ATOMIC_NUMBER = re.compile(r'(?<!\d)\d+(?:\.\d+)?(?:万|亿|人|户|时|点|个|项|份|日|月|元|%)?')


def normalized_title(title):
    title = re.sub(r'^(快讯|刚刚|最新|速报)[：: ]+', '', title)
    return re.sub(r'[^\w]|_', '', title).lower()


def update_type(title):
    return next((label for label, words in UPDATE_TYPES if any(w in title for w in words)), '报道线索')


def original_credit(doc):
    match = ATTRIBUTION.search(doc.get('content', '')[:300]+'\n'+doc.get('content', '')[-300:])
    return match.group(1).strip() if match else None


def evidence_groups(documents):
    groups = []
    for d in sorted(documents, key=lambda doc: (doc.get('published_at') or doc['collected_at'], doc['id'])):
        title = normalized_title(d['title'])
        credit = original_credit(d)
        kind = update_type(d['title'])
        url = canonical_url(d['url'])
        numbers = set(ATOMIC_NUMBER.findall(d['title']))
        found = None
        basis = ''
        for group in groups:
            if url and url == group['url']:
                found, basis = group, '同一原文链接'
                break
            if numbers != group['numbers'] or kind != group['kind']:
                continue
            other = group['title_key']
            if len(title) >= 10 and title == other:
                found, basis = group, '同标题，待核对源头'
                break
            if credit and credit == group['credit'] and min(len(title), len(other)) >= 12:
                if SequenceMatcher(None, title, other).ratio() >= .82:
                    found, basis = group, '同署名来源且标题相近'
                    break
        if found is None:
            found = {'id': d['id'], 'title': d['title'], 'title_key': title, 'url': url, 'kind': kind, 'credit': credit,
                     'numbers': numbers, 'documents': [], 'basis': ''}
            groups.append(found)
        if basis and not found['basis']:
            found['basis'] = basis
        found['documents'].append({
            **{key: d.get(key) for key in ('id','title','url','source_name','content_kind','published_at','collected_at','date_only')},
            'credit': credit,
        })
    return groups


def event_research(documents, claims):
    groups = evidence_groups(documents)
    first = min(documents, key=lambda d: (d['collected_at'], d['id']), default=None)
    milestones = []
    membership = {}
    for group in groups:
        docs = group['documents']
        first_observed = min(d['collected_at'] for d in docs)
        published_doc = next((d for d in docs if d['published_at']), None)
        stamp = published_doc['published_at'] if published_doc else first_observed
        milestones.append({'id': group['id'], 'title': group['title'], 'kind': group['kind'],
                           'basis': group['basis'], 'stamp': stamp, 'first_seen': first_observed,
                           'date_only': bool(published_doc and published_doc['date_only']),
                           'published_at': published_doc['published_at'] if published_doc else None,
                           'documents': docs, 'first_seen_group': bool(first and first['id'] in {d['id'] for d in docs})})
        membership.update({d['id']: group['id'] for d in docs})
    # Count material groups once per category; retain the exact source sentence for inspection.
    items = {d['id']: d for d in documents}
    frames = []
    for label, words in FRAMES:
        examples = []
        for group in groups:
            first_doc = items[group['id']]
            sentences = [first_doc['title'], *re.split(r'[。！？\n]', first_doc.get('content','')[:1600])]
            sentence = next((s.strip() for s in sentences if any(w in s for w in words)), None)
            if sentence:
                examples.append({'id': first_doc['id'], 'url': first_doc['url'], 'source_name': first_doc['source_name'],
                                 'excerpt': sentence[:220]})
        if examples:
            frames.append({'label': label, 'sample_count': len(examples), 'examples': examples[:3]})
    provenance = {}
    for claim in claims:
        evidence = [items[i] for i in claim['evidence_ids'] if i in items]
        group_count = len({membership[d['id']] for d in evidence})
        provenance[claim['id']] = {'material_groups': group_count, 'documents': len(evidence),
                                    'grouped_for_review': group_count < len(evidence)}
    trends = Counter(m['published_at'][:10] for m in milestones if m['published_at'])
    # Fold same-day generic reports on the board; retain their respective provenance groups.
    daily={}
    timeline=[]
    for stage in sorted(milestones,key=lambda m:(m['stamp'],m['id'])):
        if stage['kind']!='报道线索':
            timeline.append(stage)
            continue
        key=(stage['stamp'][:10],bool(stage['published_at']))
        first=daily.get(key)
        if first is None:
            stage['reported_groups']=1
            daily[key]=stage
            timeline.append(stage)
            continue
        first['reported_groups']+=1
        first['documents'].extend(stage['documents'])
        first['first_seen']=min(first['first_seen'],stage['first_seen'])
        first['first_seen_group']|=stage['first_seen_group']
        first['date_only']=bool(first['published_at'])
        first['basis']='同日采集到的普通报道，可逐条核对原文'
        first['title']=f"{key[0]} 同期报道"
    return {'milestones':timeline,
            'frames':frames, 'provenance':provenance, 'trend':[{'day':d,'count':trends[d]} for d in sorted(trends)],
            'missing_publication':sum(m['published_at'] is None for m in milestones)}


def material_change_candidates(documents, after_id):
    """Only the first observed copy offers a new update for each evidence group."""
    updates = []
    for group in evidence_groups(documents):
        d = min(group['documents'], key=lambda item: item['id'])
        if d['id'] > after_id and group['kind'] != '报道线索':
            updates.append({'kind': group['kind'], **d})
    return sorted(updates, key=lambda d:d['id'], reverse=True)
