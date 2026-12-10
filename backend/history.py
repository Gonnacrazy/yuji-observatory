"""Non-overlapping activity groups, with a separate page cursor for each group."""
from datetime import datetime,timedelta
from typing import Literal

from fastapi import APIRouter,HTTPException
from pydantic import BaseModel,Field

from . import collectors
from .db import TZ,connection,one
from .windows import Window

router=APIRouter(prefix='/api/history')
GROUPS=[('today','今天',0),('yesterday','昨日',1),('week','过去一周',6),('month','过去一个月',29),
        ('quarter','过去三个月',89),('year','过去一年',364),('older','更早',None)]


class HistoryQuery(BaseModel):
    window:Window=Field(default_factory=Window)
    q:str=Field(default='',max_length=100)
    platform:str=''
    job:str=''
    pages:dict[str,int]=Field(default_factory=dict,max_length=7)
    opened:list[str]=Field(default_factory=lambda:['today'],max_length=7)


@router.post('/{kind}')
def history(kind:Literal['tasks','manual','jobs','samples'],spec:HistoryQuery):
    now=datetime.now(TZ)
    stamp='d.collected_at' if kind=='samples' else 't.created_at'
    query_args=[]
    if kind=='samples':
        source='visible_documents d JOIN sources s ON s.id=d.source_id'
        fields='d.id,d.event_id,d.title,d.url,d.published_at,d.raw_heat,d.rank,s.name source_name'
        filters=["d.duplicate_of IS NULL","d.source_id LIKE 'social-%'"]
        if spec.platform:
            filters.append('d.source_id=?')
            query_args.append('social-'+spec.platform)
        if spec.job:
            filters.append('EXISTS(SELECT 1 FROM sample_members m WHERE m.document_id=d.id AND m.job_id=?)')
            query_args.append(spec.job)
        if spec.q:
            filters.append("""(instr(lower(d.title||' '||d.content||' '||d.url),lower(?)) OR EXISTS
                 (SELECT 1 FROM sample_members m JOIN crawler_jobs j ON m.job_id=j.id
                  WHERE m.document_id=d.id AND j.deleted_at IS NULL AND instr(lower(j.keywords),lower(?))))""")
            query_args.extend([spec.q,spec.q])
    elif kind=='jobs':
        source='crawler_jobs t'
        fields='t.id,t.keywords title,t.platform,t.status,t.captured,t.imported,t.duplicates,t.engine,t.max_items,t.error,t.finished_at'
        filters=['t.deleted_at IS NULL']
        if spec.q:
            platform=next((key for key,name in collectors.PLATFORMS.items() if name==spec.q),'')
            filters.append("(instr(lower(t.keywords||' '||t.id||' '||t.platform||' '||t.status),lower(?)) OR t.platform=?)")
            query_args.extend([spec.q,platform])
    else:
        source='visible_tasks t LEFT JOIN visible_events e ON t.event_id=e.id'
        fields="""t.id,t.event_id,t.kind,t.status,t.finished_at,t.input_tokens,t.output_tokens,t.error,
                  e.title event_title,t.question,json_array_length(t.steps) step_count"""
        filters=['(t.event_id IS NULL OR e.id IS NOT NULL)']
        if kind=='manual':
            filters.append("t.kind='collect' AND t.status='completed'")
    start,end=spec.window.bounds(now)
    if start:
        filters.extend([stamp+'>=?',stamp+'<?'])
        query_args.extend([start,end])
    sql=' FROM '+source+' WHERE '+' AND '.join(filters)
    midnight=now.replace(hour=0,minute=0,second=0,microsecond=0)
    groups=[]
    stop=None
    with connection() as c:
        c.execute('BEGIN')
        for key,label,days in GROUPS:
            start=(midnight-timedelta(days=days)).isoformat() if days is not None else None
            args=query_args.copy()
            clause=sql
            if start:
                clause+=' AND '+stamp+'>=?'
                args.append(start)
            if stop:
                clause+=' AND '+stamp+'<?'
                args.append(stop)
            count=c.execute('SELECT count(*)'+clause,args).fetchone()[0]
            page=max(0,min(spec.pages.get(key,0),(count-1)//20))
            items=[]
            if key in spec.opened and count:
                cursor=c.execute(f'SELECT {fields},{stamp} stamp'+clause+' ORDER BY stamp DESC,'+
                                 ('d.id' if kind=='samples' else 't.id')+' DESC LIMIT 20 OFFSET ?',(*args,page*20))
                items=[dict(r) for r in cursor]
            groups.append({'key':key,'label':label,'start':start,'end':stop,'count':count,'page':page,'items':items})
            stop=start
    return groups


@router.get('/job/{jid}')
def job_detail(jid:str):
    job=one('SELECT id,status FROM crawler_jobs WHERE deleted_at IS NULL AND id=?',(jid,))
    if not job:raise HTTPException(404,'采样任务不存在')
    collectors.job_progress(job)
    return job

