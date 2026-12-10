"""Conservative, event-level screening of the materials assigned to a patrol."""
import re


DIMENSIONS = {
    'public_affairs': '涉政议题',
    'public_order': '公共秩序与民生风险',
    'violent_rhetoric': '暴力威胁或煽动线索',
}
PUBLIC_AFFAIRS = re.compile(
    r'人民政府|政府部门|市政府|区政府|县政府|国务院|人大代表|全国两会|党委|政务公开|'
    r'行政处罚|行政复议|公共政策|政策征求意见|政府采购|公共权力|选举|信访'
)
PUBLIC_ORDER = re.compile(
    r'大面积停电|大范围停水|道路封闭|全线停运|公共服务中断|'
    r'紧急疏散|人员伤亡|暴力冲突|发生踩踏|恐慌性抢购|虚假预警|关键基础设施中断'
)
ADVOCACY = re.compile(
    r'(?:号召|公开煽动|煽动|呼吁|鼓动|怂恿|威胁要|扬言要|主张|必须)[^，。；！？\n]{0,24}'
    r'(?:杀害|纵火|袭击|暴力伤害|暴力攻击|殴打|实施暴力)'
)
NEGATED = re.compile(r'不要|不应|不得|禁止|反对|制止|阻止|从未|未曾|未发生|未出现|没有|不实|演练|模拟')
CONTEXT = re.compile(r'据称|网传|转述|引述|引用|报道称|报道提到|警方称|通报称|被指|辟谣|否认|谴责|可能|疑似|假设|是否')


def scan(documents):
    """Flag language for review and retain document references, without labeling speakers."""
    signals = {}
    for doc in documents:
        text=doc['title']+'。'+doc['content']
        for clause in re.split(r'[。！？；\n]',text):
            if PUBLIC_AFFAIRS.search(clause):
                record(signals,'public_affairs',doc['id'],reported=False)
            if NEGATED.search(clause):
                continue
            reported=bool(CONTEXT.search(clause))
            if PUBLIC_ORDER.search(clause):
                record(signals,'public_order',doc['id'],reported)
            if ADVOCACY.search(clause):
                record(signals,'violent_rhetoric',doc['id'],reported)
    return signals


def record(signals,kind,doc_id,reported):
    # Material with a direct assertion takes priority over a citation or speculation.
    hit=signals.setdefault(kind,{'direct_ids':[],'reported_ids':[]})
    ids=hit['reported_ids' if reported else 'direct_ids']
    if doc_id not in ids and len(ids)<3:
        ids.append(doc_id)


def summarize(candidates):
    by_kind = dict.fromkeys(DIMENSIONS,0)
    direct = dict.fromkeys(DIMENSIONS,0)
    follow_up=0
    for item in candidates:
        signals=item.get('screening',{})
        if any(key in signals for key in ('public_order','violent_rhetoric')):
            follow_up+=1
        for key,hit in signals.items():
            by_kind[key]+=1
            if hit['direct_ids']:
                direct[key]+=1
    return {'events':len(candidates),'materials':sum(len(c.get('matched_ids',[])) for c in candidates),
            'by_kind':by_kind,'direct':direct,'follow_up_events':follow_up}


def evidence_ids(candidate):
    return {i for hit in candidate.get('screening',{}).values()
            for key in ('direct_ids','reported_ids') for i in hit[key]}
