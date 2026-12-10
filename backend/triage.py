"""Evidence-led triage of public events. Ratings describe documented consequences."""
from datetime import datetime, timedelta
import re
from difflib import SequenceMatcher
from urllib.parse import urlparse

from .db import TZ, rows
from .changes import flagged_changes
from .research import original_credit

MAJOR = ('多人死亡','重大人员伤亡','大面积停电','大规模数据泄露','大范围停水','全线停运','特别重大事故','一级应急响应','关键基础设施中断')
MODERATE = ('局部停运','服务中断','停水','停电','紧急召回','停课','紧急转移','数据泄露','系统瘫痪')
ROUTINE = ('已办结','已修复','恢复正常','已恢复供水','未造成人员伤亡','咨询答复')
UNCERTAIN = re.compile(r'演练|模拟|传言|谣传|辟谣|否认|网传|可能|如果|假设|风险|隐患|疑似|尚待|并非|不实|是否|未发生|未出现|未造成|没有|未发现|排除|避免|预防|防止|预计|或将|？|\?')
IMPACT = ('大规模','大范围','大面积','多地','全国','跨省','数万','百万','数十万','关键基础设施','医院系统','公共服务中断','供应链','在野利用','广泛传播','已造成',
          'critical infrastructure','supply chain','large-scale','widespread','millions','actively exploited','hospitals','mass infection')
MALWARE = ('木马','勒索软件','勒索病毒','恶意软件','蠕虫','后门程序','trojan','backdoor','ransomware','malware','worm')
CYBER = ('数据泄露','网络攻击','网络安全事件','数据失窃','勒索攻击','零日漏洞','供应链攻击','网络瘫痪','cyberattack','cyber attack','data breach','zero-day','supply chain attack')
PUBLIC = ('恐慌性抢购','恐慌','谣言','虚假预警','挤兑','挤踏','踩踏','抢购','虚假救灾信息')
NEWS = ('重大事故','特别重大','应急响应','重大灾害','强震','地震','洪灾','洪水','紧急疏散','伤亡','紧急撤离','停航','停运','重大政策','正式施行','国家级预警')


def impact_level(check):
    if check.get('state') == 'reviewed' and check.get('verdict') == '有证据支持':
        statement = check.get('claim', '')
        if not UNCERTAIN.search(statement):
            for label, terms in [('严重', MAJOR), ('一般', MODERATE), ('常规', ROUTINE)]:
                hit = next((word for word in terms if word in statement), None)
                if hit:
                    return {'label':label, 'reason':f'已复核主张记载“{hit}”，分级仅适用于该主张。'}
        if statement.strip('。 ') == '未造成人员伤亡':
            return {'label':'待研判','reason':'仅核实无人员伤亡，其他影响尚待核对。'}
    return {'label':'待研判','reason':'尚缺已核实的具体后果，保留线索供复核。'}


def corroborated_impact(materials):
    """Only grade an affirmative outcome shared by official and distinct reporting."""
    evidence = {}
    for doc in materials:
        if doc['content_kind'] != 'fulltext' or len(doc['content']) < 100 or doc['source_id']=='manual':
            continue
        host = (urlparse(doc['url']).hostname or '').lower()
        for sentence in re.split(r'[。！？\n]', doc['content'][:3500]):
            if UNCERTAIN.search(sentence) or not re.search(r'通报|已造成|已启动|已导致|已恢复|已办结|已修复|确认|经核实',sentence):
                continue
            for label, terms in [('严重', MAJOR), ('一般', MODERATE), ('常规', ROUTINE)]:
                for word in terms:
                    if word in sentence:
                        evidence.setdefault((label,word),[]).append((host,doc['id'],doc['content'].strip(),original_credit(doc)))
    for label in ('严重','一般','常规'):
        for (level,word), entries in evidence.items():
            if level != label:
                continue
            for host, first, body, first_credit in entries:
                if not host.endswith('.gov.cn'):
                    continue
                for other, second, other_body, second_credit in entries:
                    if (first_credit and first_credit==second_credit) or other.endswith('.gov.cn') or other==host or not other or SequenceMatcher(None,body[:1000],other_body[:1000],autojunk=False).ratio()>.8:
                        continue
                    return {'label':level,'reason':f'政务原文与另一站点正文均记载“{word}”，请沿证据核对事由及范围。',
                            'evidence_ids':[first,second],'basis':'跨站材料初判'}
    return None


def classify_material(title, content):
    # Require subject and impact in the same sentence to limit unrelated co-occurrences.
    for sentence in re.split(r'[。！？\n]|(?<=\.)\s+', title + '。' + content[:1500]):
        sentence = sentence.lower()
        if not sentence.strip():
            continue
        if re.search(r'演练|模拟|防范指南|防范攻略|宣传周|科普|simulation exercise|how to protect', sentence):
            continue
        impact = next((w for w in (*MAJOR,*IMPACT) if w in sentence), None)
        if not impact:
            scale=re.search(r'(?:数|逾|近|超过)?\d+(?:\.\d+)?[万亿]余?(?:台|部|人|名|户|条|家)|(?:\d+死\d+伤|至少\d+人死亡)', sentence)
            impact=scale.group() if scale else None
        if not impact:
            continue
        for category, terms in [('高影响恶意软件', MALWARE), ('重大网安事件', CYBER),
                                ('社会公共影响', PUBLIC), ('重大新闻', NEWS)]:
            hit = next((w for w in terms if w in sentence), None)
            if hit:
                return category, f'材料提及“{hit}”和“{impact}”'
    return None


def intelligence_leads():
    change_map=flagged_changes()
    cutoff = (datetime.now(TZ)-timedelta(days=7)).isoformat()
    docs = rows('''SELECT d.id,d.event_id,d.title,d.url,d.rank,d.raw_heat,d.collected_at,
                    substr(d.content,1,1500) content,e.title event_title,s.name source_name,
                    coalesce(f.enabled,0) flagged, coalesce(f.seen_document,0) seen_document,
                    max(d.id) over(partition by d.event_id) latest_document
                 FROM visible_documents d JOIN visible_events e ON e.id=d.event_id
                 JOIN sources s ON s.id=d.source_id LEFT JOIN intel_flags f ON f.event_id=e.id
                 WHERE d.duplicate_of IS NULL AND ((d.archived=0 AND d.last_seen>=?) OR f.enabled=1)
                 ORDER BY d.collected_at DESC,d.id DESC''',(cutoff,))
    found = {}
    for doc in docs:
        match = classify_material(doc['title'],doc['content'])
        if not match:
            continue
        category, reason = match
        item = found.setdefault(doc['event_id'], {
            'id':doc['event_id'],'title':doc['event_title'],'category':category,'latest_at':doc['collected_at'],
            'flagged':bool(doc['flagged']),'unread':bool(doc['flagged'] and doc['latest_document']>doc['seen_document']), 'latest_document':doc['latest_document'],'reasons':[], 'evidence_ids':[], 'evidence':[], 'score':0})
        if reason not in item['reasons']:
            item['reasons'].append(reason)
        if len(item['evidence'])<6:
            item['evidence_ids'].append(doc['id'])
            item['evidence'].append({k:doc[k] for k in ('id','title','url','rank','raw_heat','source_name','collected_at')})
    for item in found.values():
        if item['id'] in change_map:
            item.update(change_map[item['id']])
    return sorted(found.values(),key=lambda e:(e['flagged'],e['latest_at'],e['id']),reverse=True)

