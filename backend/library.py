"""Search, soft deletion and restoration of workspace records."""
import json

from fastapi import APIRouter, HTTPException, Query

from .db import connection, now, rows

router = APIRouter(prefix='/api')
TABLES = {'events':'events','samples':'documents','jobs':'crawler_jobs'}


@router.get('/samples')
def samples(q: str = Query('', max_length=100), platform: str = '', job: str = '',
            offset: int = Query(0,ge=0), limit: int = Query(25,ge=1,le=100)):
    filters = ["d.duplicate_of IS NULL", "d.source_id LIKE 'social-%'"]
    args = []
    if platform:
        filters.append('d.source_id=?')
        args.append('social-'+platform)
    if job:
        filters.append('EXISTS(SELECT 1 FROM sample_members m WHERE m.document_id=d.id AND m.job_id=?)')
        args.append(job)
    if q.strip():
        filters.append("""(instr(lower(d.title||' '||d.content||' '||d.url),lower(?))
                   OR EXISTS(SELECT 1 FROM sample_members m JOIN crawler_jobs j ON j.id=m.job_id
                             WHERE m.document_id=d.id AND j.deleted_at IS NULL AND instr(lower(j.keywords),lower(?))))""")
        args.extend([q.strip(),q.strip()])
    sql=' FROM visible_documents d JOIN sources s ON d.source_id=s.id WHERE '+' AND '.join(filters)
    with connection() as c:
        c.execute('BEGIN')
        count=c.execute('SELECT COUNT(*)'+sql,args).fetchone()[0]
        page=c.execute('''SELECT d.id,d.event_id,d.title,d.url,d.raw_heat,d.rank,d.collected_at,d.published_at,
                                 d.archived,s.name source_name'''+sql+' ORDER BY d.id DESC LIMIT ? OFFSET ?',(*args,limit,offset))
        return {'total':count,'items':[dict(r) for r in page]}


@router.get('/library/trash')
def trash():
    return rows('''SELECT * FROM (
        SELECT 'events' kind,id,title,deleted_at FROM events WHERE deleted_at IS NOT NULL UNION ALL
        SELECT 'samples',id,title,deleted_at FROM documents WHERE deleted_at IS NOT NULL UNION ALL
        SELECT 'jobs',id,keywords,deleted_at FROM crawler_jobs WHERE deleted_at IS NOT NULL
    ) ORDER BY deleted_at DESC,kind,id DESC''')


@router.delete('/library/{kind}/{record_id}')
def remove(kind: str, record_id: str):
    raise HTTPException(428,'请先预览并确认永久删除')


@router.post('/library/{kind}/{record_id}/restore')
def restore(kind: str, record_id: str):
    table=TABLES.get(kind)
    if not table:
        raise HTTPException(404,'记录类型不存在')
    with connection() as c:
        c.execute('BEGIN IMMEDIATE')
        if kind=='samples' and c.execute('SELECT 1 FROM documents d JOIN events e ON e.id=d.event_id WHERE d.id=? AND e.deleted_at IS NOT NULL',(record_id,)).fetchone():
            raise HTTPException(409,'请先恢复所属事件')
        if not c.execute(f'UPDATE {table} SET deleted_at=NULL WHERE id=?',(record_id,)).rowcount:
            raise HTTPException(404,'记录不存在')
    return {'ok':True}

