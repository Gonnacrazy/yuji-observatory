"""Independent research views over archived-aware local collection records."""
import asyncio
from collections import defaultdict
from datetime import datetime, timedelta

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from . import config, model_pool
from .db import TZ, connection
from .event_graph import build_event_graph
from .research import normalized_title
from . import situation_analysis
from .windows import Window

router = APIRouter(prefix='/api/observatory')
THEMES = ['社会热点', '消费民生', '公共服务', '科技产业', '经济观察', '综合资讯']
CHANNELS = [
    ('social-xhs', '小红书', '专题帖子', 'xhs'),
    ('social-wb', '微博', '专题帖子', 'wb'),
    ('social-dy', '抖音', '专题图文 / 视频文字', 'dy'),
    ('social-wechat', '微信公众号', '指定文章', None),
    ('weibo', '微博热搜', '榜单样本', None),
    ('baidu', '百度热搜', '榜单样本', None),
    ('toutiao', '今日头条热点', '榜单样本', None),
    ('36kr', '36氪', '快讯', None),
    ('news', '新闻与公开通报', '新闻站点合集', None),
]
SPECIAL = [item[0] for item in CHANNELS if item[0]!='news']


class Scope(BaseModel):
    window: Window = Field(default_factory=lambda: Window(preset='7'))
    theme: str = Field(default='社会热点',max_length=20)
    q: str = Field(default='',max_length=100)
    event_id: int | None = Field(default=None,gt=0)
    include: list[int] = Field(default_factory=list,max_length=80)
    offset: int = Field(default=0,ge=0)
    search: str = Field(default='',max_length=100)


def events_in_scope(spec, start, stop, *, by_discovery=True):
    conditions, values = [], []
    if by_discovery and start is not None:
        conditions.extend(['e.first_seen>=?', 'e.first_seen<?'])
        values.extend([start,stop])
    if spec.event_id:
        conditions.append('e.id=?')
        values.append(spec.event_id)
    else:
        if spec.theme and spec.theme not in THEMES:
            raise HTTPException(422,'请选择有效事件主题')
        if spec.theme:
            conditions.append('e.category=?')
            values.append(spec.theme)
        term = spec.q.strip()
        if term:
            conditions.append("""(instr(lower(e.title),lower(?)) OR instr(lower(e.keywords),lower(?))
                     OR EXISTS (SELECT 1 FROM visible_documents d WHERE event_id=e.id
                         AND instr(lower(d.title||' '||substr(d.content,1,1500)),lower(?))))""")
            values.extend([term,term,term])
    return (' AND '.join(conditions) or '1=1'), values


def event_query(where):
    return f"""SELECT e.id,e.title,e.category,e.first_seen,
        count(d.id) document_count,max(d.collected_at) latest_at,
        count(d.id) + e.watched*3 score
        FROM visible_events e JOIN visible_documents d ON d.event_id=e.id AND d.duplicate_of IS NULL
        WHERE {where} GROUP BY e.id"""


@router.post('/theme/events')
def theme_events(spec: Scope):
    return event_catalog(spec, 13, counted=False)


@router.post('/theme/events/page')
def theme_event_page(spec: Scope):
    return event_catalog(spec, 12, counted=True)


def event_catalog(spec: Scope, page_size: int, *, counted: bool):
    start, stop = spec.window.bounds()
    where, args = events_in_scope(spec,start,stop)
    term = spec.search.strip()
    where += ' AND (instr(lower(e.title),lower(?)) OR CAST(e.id AS TEXT)=?)'
    search_args = [term,term.removeprefix('#')]
    with connection() as c:
        c.execute('BEGIN')
        args = (*args, *search_args)
        sql = event_query(where)
        total = c.execute(f'SELECT count(*) FROM ({sql})', args).fetchone()[0] if counted else None
        items = [dict(r) for r in c.execute(sql +
                 ' ORDER BY e.first_seen DESC,e.id DESC LIMIT ? OFFSET ?',(*args,page_size,spec.offset))]
        return {'items': items, 'total': total} if counted else items


@router.post('/theme')
def theme_view(spec: Scope):
    start, stop = spec.window.bounds()
    where, args = events_in_scope(spec,start,stop)
    with connection() as c:
        total = c.execute('SELECT count(*) FROM ('+event_query(where)+')',args).fetchone()[0]
        records = {r['id']:dict(r) for r in c.execute(event_query(where)+
                   ' ORDER BY score DESC,latest_at DESC,e.id DESC LIMIT 105',args)}
        included = sorted({i for i in spec.include if 0<i<=2**63-1} - records.keys())
        if included:
            included_where, included_args = events_in_scope(spec,start,stop,by_discovery=False)
            placeholders = ','.join('?' for _ in included)
            for r in c.execute(event_query(included_where+f' AND e.id IN ({placeholders})'),(*included_args,*included)):
                outside_window = start is not None and not start <= r['first_seen'] < stop
                records[r['id']] = {**dict(r), 'manual_only': outside_window}
    graph = build_event_graph(list(records.values()),limit=44,included=spec.include)
    by_id = {n['id']:n for n in graph['nodes']}
    duplicates, links = [], []
    for edge in graph['links']:
        a,b = (normalized_title(by_id[edge[k]]['name']) for k in ('source','target'))
        similarity = edge.get('metrics',{}).get('title_similarity',0)
        if edge['status']=='candidate' and min(len(a),len(b))>=12 and (a in b or b in a or similarity>=.78):
            duplicates.append(edge)
        else:
            links.append(edge)
    linked = {e[k] for e in links for k in ('source','target')}
    return {**graph, 'links':links, 'duplicate_candidates':duplicates,
            'isolated_count':len(by_id)-len(linked),'scope_total':total,'start':start,'end':stop}


def compare_bounds(window):
    # The comparison requires a finite interval so sampling gaps can be displayed.
    if window.preset=='all':
        window=Window(preset='365')
    start,stop=window.bounds()
    first,last=datetime.fromisoformat(start),datetime.fromisoformat(stop)
    span=(last-first).total_seconds()
    if span<=0:
        raise HTTPException(422,'当前时段没有可比较的时间点')
    if span<=2*86400:
        step='hour'
        first=first.replace(minute=0,second=0,microsecond=0)
        tick=lambda t:t+timedelta(hours=1)
        prefix=13
    elif span<=100*86400:
        step='day'
        first=first.replace(hour=0,minute=0,second=0,microsecond=0)
        tick=lambda t:t+timedelta(days=1)
        prefix=10
    else:
        step='month'
        first=first.replace(day=1,hour=0,minute=0,second=0,microsecond=0)
        tick=lambda t:(t.replace(day=28)+timedelta(days=4)).replace(day=1)
        prefix=7
    buckets = []
    while first < last:
        buckets.append(first.isoformat()[:prefix])
        if len(buckets)>180:
            raise HTTPException(422,'请选择不超过 180 个月的时间范围')
        first=tick(first)
    return start,stop,step,prefix,buckets


def compare_materials(spec,start,stop):
    where,args=events_in_scope(spec,start,stop,by_discovery=False)
    stamp="CASE WHEN d.published_at IS NOT NULL AND s.kind NOT IN ('dated_links','piyao') THEN d.published_at ELSE ds.first_seen END"
    with connection() as c:
        if spec.event_id and not c.execute('SELECT 1 FROM visible_events WHERE id=?',(spec.event_id,)).fetchone():
            raise HTTPException(404,'所选事件已离开可用范围')
        return [dict(r) for r in c.execute(f"""SELECT d.id,d.title,d.url,d.published_at,d.collected_at,
            CASE WHEN d.source_id=ds.source_id THEN d.rank END rank,CASE WHEN d.source_id=ds.source_id THEN d.raw_heat END raw_heat,
            d.source_id original_source,ds.source_id,s.name source_name,s.category,{stamp} stamp
            FROM visible_documents d JOIN visible_events e ON e.id=d.event_id
            JOIN document_sources ds ON ds.document_id=d.id JOIN sources s ON s.id=ds.source_id
            WHERE d.duplicate_of IS NULL AND ds.source_id!='manual' AND ({where}) AND {stamp}>=? AND {stamp}<?
            ORDER BY stamp DESC,d.id DESC""",(*args,start,stop))]


def coverage(start,stop,prefix):
    checks=defaultdict(list)
    placeholders=','.join('?' for _ in SPECIAL)
    with connection() as c:
        for r in c.execute(f"""SELECT r.*,CASE WHEN r.source_id IN ({placeholders}) THEN r.source_id ELSE 'news' END channel
                          FROM source_runs r WHERE started_at>=? AND started_at<?""",(*SPECIAL,start,stop)):
            checks[r['channel']].append((r['started_at'],r['status']=='success'))
        for r in c.execute("""SELECT platform,created_at,status FROM crawler_jobs WHERE deleted_at IS NULL
             AND created_at>=? AND created_at<? AND status NOT IN ('waiting','running')""",(start,stop)):
            checks['social-'+r['platform']].append((r['created_at'],r['status'] in ('completed','partial','empty')))
        for r in c.execute('''SELECT last_checked,status FROM article_targets
                WHERE last_checked>=? AND last_checked<?''',(start,stop)):
            checks['social-wechat'].append((r['last_checked'],r['status']=='healthy'))
        archived = {r['source_id']:r['n'] for r in c.execute("""SELECT d.source_id,count(*) n FROM documents d
             JOIN events e ON e.id=d.event_id WHERE (e.archived_at IS NOT NULL OR d.archived=1)
             AND e.deleted_at IS NULL AND d.deleted_at IS NULL AND d.duplicate_of IS NULL
             AND coalesce(d.published_at,d.collected_at)>=? AND coalesce(d.published_at,d.collected_at)<?
             GROUP BY d.source_id""",(start,stop))}
    archived['news']=sum(n for sid,n in archived.items() if sid not in SPECIAL and sid!='manual')
    return {key:{'success':sum(ok for _,ok in checks[key]),
                 'failed':sum(not ok for _,ok in checks[key]),
                 'active_buckets':sorted({stamp[:prefix] for stamp,ok in checks[key] if ok}),
                 'archived':archived.get(key,0)}
            for key,*_ in CHANNELS}


@router.post('/compare')
def compare(spec: Scope):
    start,stop,step,prefix,buckets=compare_bounds(spec.window)
    samples=compare_materials(spec,start,stop)
    checks=coverage(start,stop,prefix)
    groups=defaultdict(dict)
    for item in samples:
        source=item['source_id']
        if source in SPECIAL:
            key=source
        elif item['category'] in ('新闻资讯','网安通报','权威回应'):
            key='news'
        else:
            continue
        groups[key].setdefault(item['id'],item)
    panels=[]
    for key,label,kind,_ in CHANNELS:
        entries=list(groups[key].values())
        check=checks[key]
        days=defaultdict(int)
        for item in entries:
            days[item['stamp'][:prefix]]+=1
        counts=[days[b] if b in days else 0 if b in check['active_buckets'] else None for b in buckets]
        status=('已观测到样本' if entries else '已运行 · 未观测到样本' if check['success']
                else '采样未完成' if check['failed'] else '未覆盖')
        panels.append({'id':key,'label':label,'kind':kind,'total':len(entries),'coverage':status,
                       'values':counts,'examples':entries[:4],**check})
    return {'buckets':buckets,'step':step,'start':start,'end':stop,'panels':panels,'collector_enabled':config.COLLECTOR_ENABLED}


@router.get('/situation')
def situation(hours: int = 24, theme: str = '', bucket: int | None = None):
    """Bounded, archive-aware aggregates for the presentation screen."""
    steps = {24:3600, 72:10800, 168:21600}
    if hours not in steps or theme and theme not in THEMES:
        raise HTTPException(422,'请选择有效的态势时段和主题')
    now = datetime.now(TZ).replace(microsecond=0)
    anchor = int(now.timestamp())
    step = steps[hours]
    beijing_offset = 8*3600
    current = anchor-(anchor+beijing_offset)%step
    first = current-hours*3600+step
    points = list(range(first,current+1,step))
    focus_bucket = bucket if bucket in points else None
    focus_start = focus_bucket if focus_bucket is not None else first
    focus_end = min(anchor+1,focus_start+step) if focus_bucket is not None else anchor+1

    def stamp(epoch):
        return datetime.fromtimestamp(epoch,TZ).isoformat()

    base = """FROM visible_documents d JOIN visible_events e ON e.id=d.event_id
              WHERE d.duplicate_of IS NULL AND d.collected_at>=? AND d.collected_at<?"""
    focus = base + (" AND e.category=?" if theme else "")
    focus_args = (stamp(focus_start),stamp(focus_end),theme) if theme else (stamp(focus_start),stamp(focus_end))
    series = {name:[0]*len(points) for name in THEMES}
    with connection() as c:
        c.execute('BEGIN')
        for row in c.execute("""SELECT e.category,CAST((CAST(strftime('%s',d.collected_at) AS INTEGER)-?)/? AS INTEGER) slot,
                                    count(*) count """+base+" GROUP BY 1,2",
                             (first,step,stamp(first),stamp(anchor+1))):
            series.get(row['category'],series['综合资讯'])[row['slot']] += row['count']
        totals = dict(c.execute("SELECT count(*) materials,count(DISTINCT d.event_id) events,count(DISTINCT d.source_id) sources "+focus,focus_args).fetchone())
        event_rows = [dict(row) for row in c.execute("""SELECT e.id,e.title,e.category,count(*) count,
              count(DISTINCT d.source_id) sources,max(d.collected_at) last_seen """+focus+
              " GROUP BY e.id ORDER BY count DESC,last_seen DESC,e.id DESC LIMIT 7",focus_args)]
        source_rows = [dict(row) for row in c.execute("""WITH material AS (
              SELECT d.source_id,count(*) materials """+focus+""" GROUP BY d.source_id
            ), runs AS (
              SELECT source_id,count(*) checks,sum(status='success') success
              FROM source_runs WHERE started_at>=? AND started_at<? GROUP BY source_id
            )
            SELECT s.id,s.name,coalesce(m.materials,0) materials,coalesce(r.checks,0) checks,
                   coalesce(r.success,0) success FROM sources s
            LEFT JOIN material m ON m.source_id=s.id LEFT JOIN runs r ON r.source_id=s.id
            WHERE m.source_id IS NOT NULL OR r.source_id IS NOT NULL OR s.enabled=1 AND s.kind NOT IN ('external','manual')
            ORDER BY materials DESC,checks DESC,s.id""",(*focus_args,stamp(focus_start),stamp(focus_end)))]
        observations = situation_analysis.observations(c,event_rows,stamp(focus_start),stamp(focus_end))
        scope = situation_analysis.scope_key(hours,theme,focus_bucket)
        brief = situation_analysis.existing_brief(c,scope,situation_analysis.fingerprint_of(observations))
        can_run = not situation_analysis.limit_reached(c) and model_pool.configured(c)
    return {
        'time':now.isoformat(), 'start':stamp(first), 'end':stamp(anchor),
        'step_hours':step//3600, 'buckets':[{'id':point,'time':stamp(point)} for point in points],
        'topics':[{'name':name,'count':sum(values),'values':values} for name,values in series.items()],
        'focus':{'bucket':focus_bucket,'start':stamp(focus_start),'end':stamp(focus_end-1),**totals,
                 'events_list':event_rows,'source_list':source_rows,'observations':observations},
        'brief':brief,'agent_available':can_run,
    }


@router.post('/situation/brief')
async def situation_brief(spec: situation_analysis.BriefRequest):
    data = await asyncio.to_thread(situation,spec.hours,spec.theme,spec.bucket)
    return situation_analysis.request_brief(spec.hours,spec.theme,data['focus'])
