"""Time-scoped operations. The confirmation signs the actual rows inside a write transaction."""
import hashlib
import hmac
import json
import secrets
from datetime import datetime, timedelta
from typing import Literal

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from .db import TZ, connection, encode, now, one, rows
from .windows import Window
from . import capture_cleanup

router=APIRouter(prefix='/api/manage')
_key=secrets.token_bytes(32)
Kind=Literal['events','tasks','manual','jobs','samples','documents']
TABLE={'events':'events','tasks':'tasks','manual':'tasks','jobs':'crawler_jobs','samples':'documents','documents':'documents'}
STAMP={'events':'first_seen','tasks':'created_at','manual':'created_at','jobs':'created_at','samples':'collected_at','documents':'collected_at'}


@router.get('/display')
def get_display():
    return json.loads(one('SELECT spec FROM display_setting WHERE id=1')['spec'])


@router.put('/display')
def save_display(window:Window):
    with connection() as c:
        c.execute('UPDATE display_setting SET spec=? WHERE id=1',(window.model_dump_json(),))
    return window


class Selection(BaseModel):
    kind: Kind
    action: Literal['archive','restore','delete']
    window: Window
    section: Literal['active','archived','all','legacy']='active'
    record_id: str | None = Field(default=None,max_length=100)
    anchor: datetime | None=None
    signature: str | None=None


def pick(c, spec, anchor):
    kind=spec.kind
    table=TABLE[kind]
    if spec.action!='delete' and kind not in ('events','samples','documents'):
        raise HTTPException(422,'此类记录仅支持删除')
    if spec.action!='delete' and spec.section not in ('active','archived'):
        raise HTTPException(422,'归档与恢复需要指定对应状态')
    if spec.action=='restore' and spec.section!='archived' or spec.action=='archive' and spec.section!='active':
        raise HTTPException(422,'操作与当前状态不符')
    filters,args=[],[]
    if spec.record_id:
        filters.append('id=?')
        args.append(spec.record_id)
    elif spec.window.preset=='all':
        raise HTTPException(422,'批量操作需要选择具体日期范围')
    start,end=spec.window.bounds(anchor)
    if start:
        filters.extend([STAMP[kind]+'>=?',STAMP[kind]+'<?'])
        args.extend([start,end])
    if table!='tasks':
        filters.append('deleted_at IS NOT NULL' if spec.section=='legacy' else 'deleted_at IS NULL')
    if table=='tasks' and spec.section=='active':
        filters.append('id IN (SELECT id FROM visible_tasks)')
    if kind=='manual':
        filters.append("kind='collect' AND status='completed'")
    if table=='documents':
        filters.append('duplicate_of IS NULL')
        if kind=='samples':filters.append("source_id LIKE 'social-%'")
        if spec.section in ('active','archived'):
            filters.append('event_id IN (SELECT id FROM visible_events)')
            filters.append('archived='+str(int(spec.section=='archived')))
    elif table=='events' and spec.section in ('active','archived'):
        filters.append('archived_at IS '+('NOT NULL' if spec.section=='archived' else 'NULL'))
    query=f'SELECT id FROM {table} WHERE '+(' AND '.join(filters) or '1=1')
    c.execute('CREATE TEMP TABLE picked(id PRIMARY KEY)')
    c.execute('INSERT INTO picked '+query,args)
    return start,end


def deps(c,kind):
    # Lists are materialized before any deletion, including dependent duplicate copies.
    event_q='SELECT id FROM picked' if kind=='events' else 'SELECT NULL AS id WHERE 0'
    c.execute('CREATE TEMP TABLE ev AS '+event_q)
    c.execute("""CREATE TEMP TABLE doc AS WITH RECURSIVE chosen(id) AS (
                 SELECT id FROM documents WHERE event_id IN ev OR (? IN ('samples','documents') AND id IN picked)
                 UNION SELECT d.id FROM documents d JOIN chosen ON d.duplicate_of=chosen.id) SELECT id FROM chosen""",(kind,))
    c.execute("""CREATE TEMP TABLE rev AS SELECT id FROM revisions WHERE event_id IN ev OR
                 EXISTS(SELECT 1 FROM json_each(evidence_ids) WHERE value IN doc)""")
    c.execute("""CREATE TEMP TABLE cl AS SELECT id FROM claims WHERE event_id IN ev OR EXISTS(
                 SELECT 1 FROM json_each(evidence_ids) WHERE value IN doc) OR id IN
                 (SELECT claim_id FROM claim_history WHERE EXISTS(SELECT 1 FROM json_each(evidence_ids) WHERE value IN doc))""")
    c.execute("""CREATE TEMP TABLE rel AS SELECT id FROM graph_relations WHERE source_event_id IN ev OR
                 target_event_id IN ev OR EXISTS(SELECT 1 FROM json_each(evidence_ids) WHERE value IN doc)""")
    c.execute("""CREATE TEMP TABLE work AS SELECT id FROM tasks WHERE event_id IN ev OR
                 (? IN ('manual','tasks') AND id IN picked) OR id IN (SELECT task_id FROM revisions WHERE id IN rev)
                 OR EXISTS(SELECT 1 FROM json_each(tasks.result,'$.findings') f,json_each(f.value,'$.evidence_ids') i WHERE i.value IN doc)""",(kind,))
    c.execute("""CREATE TEMP TABLE rpt AS SELECT id FROM daily_reports r WHERE EXISTS(
                 SELECT 1 FROM json_each(r.content,'$.findings') f,json_each(f.value,'$.evidence_ids') i WHERE i.value IN doc)
                 OR EXISTS(SELECT 1 FROM json_each(r.content,'$.evidence') d WHERE json_extract(d.value,'$.id') IN doc)
                 OR EXISTS(SELECT 1 FROM json_each(r.content,'$.event_ids') e WHERE e.value IN ev)""")


def purge(c,kind):
    capture_cleanup.queue(c,kind)
    if c.execute('SELECT 1 FROM doc LIMIT 1').fetchone():
        doc_ids={r[0] for r in c.execute('SELECT id FROM doc')}
        ev_ids={r[0] for r in c.execute('SELECT id FROM ev')}
        for report in c.execute('SELECT id,content FROM patrol_reports').fetchall():
            content=json.loads(report['content'])
            candidates=content.get('candidates',[])
            kept=[item for item in candidates if item['event_id'] not in ev_ids
                  and not any(d['id'] in doc_ids for d in item['evidence'])
                  and not doc_ids.intersection(item.get('verification',{}).get('evidence_ids',[]))]
            if len(kept)!=len(candidates):
                content['candidates']=kept
                c.execute('UPDATE patrol_reports SET content=? WHERE id=?',(encode(content),report['id']))
    for table,selected in [('events','ev'),('documents','doc')]:
        c.execute(f"""INSERT INTO id_watermark SELECT ?,max(id) FROM {selected} HAVING count(*)>0
                    ON CONFLICT(name) DO UPDATE SET last_id=max(last_id,excluded.last_id)""",(table,))
    c.execute('INSERT OR IGNORE INTO suppressed_material SELECT fingerprint FROM documents WHERE id IN doc')
    c.execute("""INSERT INTO removed_usage SELECT substr(created_at,1,10),sum(input_tokens+output_tokens) FROM tasks
                 WHERE id IN work GROUP BY 1 ON CONFLICT(day) DO UPDATE SET tokens=tokens+excluded.tokens""")
    for table,where in [
        ('claim_history','claim_id IN cl'),('claims','id IN cl'),('graph_relations','id IN rel'),
        ('revisions','id IN rev'),('daily_reports','id IN rpt'),('intel_flags','event_id IN ev'),
        ('event_changes','event_id IN ev OR related_event_id IN ev'),('sample_members','document_id IN doc'),
        ('document_versions','document_id IN doc'),('observations','document_id IN doc'),('document_sources','document_id IN doc')
    ]:
        c.execute(f'DELETE FROM {table} WHERE {where}')
    for table in ('daily_reports','revisions'):
        c.execute(f'UPDATE {table} SET task_id=NULL WHERE task_id IN work')
    c.execute('DELETE FROM tasks WHERE id IN work')
    c.execute('DELETE FROM documents WHERE id IN doc')
    c.execute('DELETE FROM events WHERE id IN ev')
    if kind=='jobs':
        c.execute("""INSERT INTO removed_jobs SELECT substr(created_at,1,10),platform,count(*) FROM crawler_jobs
                     WHERE id IN picked GROUP BY 1,2 ON CONFLICT(day,platform) DO UPDATE SET n=n+excluded.n""")
        c.execute('DELETE FROM sample_members WHERE job_id IN picked')
        c.execute('DELETE FROM crawler_jobs WHERE id IN picked')


def operation(spec, apply=False):
    clock=datetime.now(TZ)
    anchor=spec.anchor or clock
    if anchor.tzinfo is None or apply and (not spec.anchor or abs((clock-anchor).total_seconds())>600):
        raise HTTPException(409,'预览已过期，请重新核对范围')
    with connection() as c:
        c.execute('BEGIN IMMEDIATE' if apply else 'BEGIN')
        start,end=pick(c,spec,anchor)
        deps(c,spec.kind)
        tables=['picked','doc','work','cl','rev','rel','rpt'] if spec.action=='delete' else ['picked','doc']
        manifest={t:[r[0] for r in c.execute('SELECT id FROM '+t+' ORDER BY id')] for t in tables}
        count=len(manifest['picked'])
        title_column={'events':'title','documents':'title','tasks':'kind','crawler_jobs':'keywords'}[TABLE[spec.kind]]
        examples=[r[0] for r in c.execute(f'SELECT {title_column} FROM {TABLE[spec.kind]} WHERE id IN picked ORDER BY {STAMP[spec.kind]} DESC LIMIT 3')]
        busy=c.execute("""SELECT 1 FROM tasks WHERE status IN ('running','queued') AND (id IN work OR
                       event_id IN (SELECT event_id FROM documents WHERE id IN doc)) LIMIT 1""").fetchone()
        if spec.kind=='jobs':
            busy=c.execute("SELECT 1 FROM crawler_jobs WHERE status IN ('waiting','running') AND id IN picked LIMIT 1").fetchone()
        signature=hmac.new(_key,encode([spec.model_dump(exclude={'signature','anchor'}),anchor.isoformat(),manifest]).encode(),hashlib.sha256).hexdigest()
        if apply:
            if not hmac.compare_digest(signature,spec.signature or ''):
                raise HTTPException(409,'命中记录已有变化，请重新预览')
            if busy:
                raise HTTPException(409,'范围内有运行中的任务，请等待完成或调整范围')
            c.execute('UPDATE library_version SET revision=revision+1 WHERE id=1')
            if spec.action=='delete':
                purge(c,spec.kind)
            elif spec.kind=='events':
                c.execute('UPDATE events SET archived_at=? WHERE id IN picked',(now() if spec.action=='archive' else None,))
            else:
                c.execute('UPDATE documents SET archived=? WHERE id IN doc',(int(spec.action=='archive'),))
        return {'count':count,'examples':examples,'related':{t:len(v) for t,v in manifest.items()},'busy':bool(busy),'start':start,'end':end,
                'anchor':anchor.isoformat(),'signature':signature,'applied':apply}


@router.post('/preview')
def preview(spec:Selection):
    return operation(spec)


@router.post('/apply')
def apply_operation(spec:Selection):
    result=operation(spec,True)
    if spec.action=='delete':
        capture_cleanup.drain()
        result['cleanup_pending']=one('SELECT count(*) n FROM capture_cleanup')['n']
    return result


@router.get('/archives')
def archives(q:str='',offset:int=Query(0,ge=0)):
    sql=""" FROM (SELECT 'events' kind,id,title,first_seen stamp FROM events WHERE archived_at IS NOT NULL AND deleted_at IS NULL
           UNION ALL SELECT 'documents',d.id,d.title,d.collected_at FROM documents d JOIN visible_events e ON e.id=d.event_id
           WHERE d.archived=1 AND d.duplicate_of IS NULL AND d.deleted_at IS NULL) WHERE instr(lower(title),lower(?))"""
    with connection() as c:
        c.execute('BEGIN')
        total = c.execute('SELECT count(*)'+sql,(q[:100],)).fetchone()[0]
        items = [dict(row) for row in c.execute('SELECT *'+sql+' ORDER BY stamp DESC,kind,id DESC LIMIT 30 OFFSET ?',(q[:100],offset))]
    return {'items':items,'total':total}

