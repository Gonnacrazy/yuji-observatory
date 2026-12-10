import asyncio
import hashlib
import ipaddress
import json
import logging
import mimetypes
import secrets
import socket
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import urljoin, urlparse

import httpx
from bs4 import BeautifulSoup
from dotenv import set_key
from fastapi import FastAPI, HTTPException, Request
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, SecretStr

from . import config, model_pool
from . import collectors, messaging, patrol_work, campaigns, capture_cleanup
from .extensions import router as extension_router
from .management import router as management_router
from .history import router as history_router
from .workbench import router as workbench_router
from .observatory import router as observatory_router
from . import campaign_reports  # registers reporting routes on the campaigns router
from .research import event_research
from .changes import flagged_changes
from .library import router as library_router
from .intelligence import evidence_graph, focus_events
from .model_pool import PoolInput
from .agents import budget, follow_event, run_agent
from .db import next_record_id, TZ, connection, encode, init_db, now, one, rows
from .pipeline import category as classify, collect, create_task, event_list, graph_data, ingest, keywords
from .sources import Item, clean, decode, register_sources, valid_link

jobs: set[asyncio.Task] = set()
logger = logging.getLogger('yuji')


def launch(coro):
    task = asyncio.create_task(coro)
    jobs.add(task)

    def done(t):
        jobs.discard(t)
        if not t.cancelled() and t.exception():
            logger.error('Background task failed: %s', type(t.exception()).__name__)

    task.add_done_callback(done)
    return task


async def scheduler():
    while True:
        try:
            await asyncio.to_thread(capture_cleanup.drain)
            if config.COLLECTOR_ENABLED:
                due = rows("SELECT * FROM sources WHERE enabled=1 AND kind NOT IN ('manual','external')")
                timestamp = datetime.now(TZ)
                due = [s for s in due if not s['last_attempt'] or (timestamp-datetime.fromisoformat(s['last_attempt'])).total_seconds() >= s['interval_seconds']]
                if due:
                    await collect(create_task('scheduled_collect'), [s['id'] for s in due], due_only=True)
            if config.COLLECTOR_ENABLED:
                await collectors.auto_sample_tick()
                for target in rows('SELECT * FROM article_targets WHERE enabled=1'):
                    if not target['last_checked'] or (datetime.now(TZ)-datetime.fromisoformat(target['last_checked'])).total_seconds() >= 1800:
                        await collectors.collect_target(target)
            for e in rows('SELECT * FROM visible_events WHERE watched=1'):
                if not e['last_followup'] or (datetime.now(TZ)-datetime.fromisoformat(e['last_followup'])).total_seconds() >= e['watch_interval']:
                    active = one("SELECT id FROM tasks WHERE event_id=? AND kind='followup' AND status IN ('queued','running')", (e['id'],))
                    if not active:
                        await follow_event(create_task('followup', e['id']), e['id'])
            with connection() as c:
                c.execute('DELETE FROM observations WHERE observed_at<?', ((datetime.now(TZ)-timedelta(days=30)).isoformat(),))

        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.error('Scheduler cycle failed: %s', type(exc).__name__)
        await asyncio.sleep(30)


@asynccontextmanager
async def lifespan(app):
    init_db()
    campaigns.init()
    patrol_work.init()
    register_sources()
    collectors.register_platforms()
    collectors.backfill_members()
    await messaging.start_services()
    worker = launch(scheduler())
    campaign_worker = launch(campaigns.worker())
    patrol_worker = launch(patrol_work.worker())
    yield
    worker.cancel()
    campaign_worker.cancel()
    patrol_worker.cancel()
    await messaging.stop_services()
    for task in list(jobs):
        task.cancel()
    await asyncio.gather(*list(jobs), return_exceptions=True)


app = FastAPI(title='舆迹 · 多源舆情观测 API', version='0.7.0', lifespan=lifespan)


@app.middleware('http')
async def auth(request: Request, call_next):
    if request.url.path.startswith('/api') and request.url.path != '/api/health':
        if config.API_TOKEN:
            supplied = request.headers.get('authorization', '').removeprefix('Bearer ')
            if not secrets.compare_digest(supplied, config.API_TOKEN):
                return JSONResponse({'detail': '需要 API 访问令牌，请在连接设置中填写'}, status_code=401)
        else:
            # No-token mode is local-only, including a guard against reverse-proxy exposure.
            peer = request.client.host if request.client else ''
            host = request.headers.get('host', '').split(':')[0]
            if peer not in ('127.0.0.1', '::1', 'testclient') or host not in ('127.0.0.1', 'localhost', '[', 'testserver'):
                return JSONResponse({'detail': '非本机访问必须先配置 API_TOKEN'}, status_code=403)
        origin = request.headers.get('origin')
        if origin and request.method not in ('GET', 'HEAD', 'OPTIONS'):
            origin_host = urlparse(origin).hostname
            allowed = origin_host == request.url.hostname or (origin_host in ('127.0.0.1', 'localhost') and request.url.hostname in ('127.0.0.1', 'localhost'))
            if not allowed:
                return JSONResponse({'detail': '不允许跨站写操作；请使用同域 /api 代理'}, status_code=403)
    if request.method=='GET' and request.url.path in ('/api/dashboard','/api/events','/api/graph','/api/focus','/api/intelligence','/api/snapshot'):
        from .windows import Window
        from .db import display_bounds
        spec=one('SELECT spec FROM display_setting WHERE id=1')
        window=Window.model_validate_json(spec['spec'])
        token=display_bounds.set(window.bounds() if window.preset!='all' else None)
        try:
            return await call_next(request)
        finally:
            display_bounds.reset(token)
    return await call_next(request)


@app.get('/api/health')
def health():
    return {'status': 'ok', 'time': now(), 'service': 'yuji', 'version': '0.7.0'}


def require_event(event_id):
    event = one('SELECT * FROM visible_events WHERE id=?', (event_id,))
    if not event:
        raise HTTPException(404, '事件不存在')
    return event


def unpack_task(t):
    t['steps'] = json.loads(t['steps'])
    t['result'] = json.loads(t['result']) if t['result'] else None
    return t


def included_events(value: str):
    # Bound graph expansion to the maximum number of browser-selected events.
    try:
        ids = tuple(sorted(set(map(int,value.split(','))))) if value else ()
    except ValueError:
        raise HTTPException(422, '事件编号格式无效') from None
    if len(ids)>80 or any(i<1 or i>2**63-1 for i in ids):
        raise HTTPException(422, '最多指定 80 个有效事件编号')
    return ids


@app.get('/api/dashboard')
def dashboard(include: str = ""):
    today = now()[:10]
    source_list = sources()
    stats = {
        'intel_flags': sum(change['unread'] for change in flagged_changes().values()),
        'events': one('SELECT COUNT(DISTINCT event_id) n FROM visible_documents WHERE archived=0')['n'],
        'documents': one('SELECT COUNT(*) n FROM visible_documents WHERE duplicate_of IS NULL')['n'],
        'today_documents': one('SELECT COUNT(*) n FROM visible_documents WHERE substr(collected_at,1,10)=? AND archived=0 AND duplicate_of IS NULL', (today,))['n'],
        'archived_documents': one('SELECT COUNT(*) n FROM documents d JOIN events e ON e.id=d.event_id WHERE (d.archived=1 OR e.archived_at IS NOT NULL) AND d.deleted_at IS NULL AND e.deleted_at IS NULL AND d.duplicate_of IS NULL')['n'],
        'fulltext': one("SELECT COUNT(*) n FROM visible_documents WHERE content_kind='fulltext'")['n'],
        'watched': one('SELECT COUNT(*) n FROM visible_events WHERE watched=1')['n'],
        'pending_claims': one("SELECT COUNT(*) n FROM claims WHERE event_id IN (SELECT id FROM visible_events) AND status IN ('待核验','证据不足','存在冲突')")['n'],
        'healthy_sources': sum(s['status'] == 'healthy' and not s['stale'] and s['enabled'] and not s['content_stale'] for s in source_list),
        'enabled_sources': sum(bool(s['enabled']) for s in source_list),
    }
    trend = rows("SELECT substr(collected_at,1,13) bucket,COUNT(*) count FROM visible_documents WHERE collected_at>? AND archived=0 AND duplicate_of IS NULL GROUP BY bucket ORDER BY bucket", ((datetime.now(TZ)-timedelta(days=1)).isoformat(),))
    distribution = rows('SELECT e.category name,COUNT(DISTINCT e.id) value FROM visible_events e JOIN visible_documents d ON d.event_id=e.id AND d.archived=0 GROUP BY e.category ORDER BY value DESC')
    latest = rows('''SELECT d.id,d.event_id,d.title,d.collected_at,d.published_at,d.content_kind,s.name source_name
                     FROM visible_documents d JOIN sources s ON s.id=d.source_id WHERE d.archived=0 AND d.duplicate_of IS NULL ORDER BY d.id DESC LIMIT 12''')
    return {'time': now(), 'stats': stats, 'trend': trend, 'distribution': distribution,
            'events': event_list(limit=10), 'latest': latest, 'sources': source_list, 'budget': budget(),
            'graph': evidence_graph(included=included_events(include)), 'focus': focus_events(8), 'collector_enabled': config.COLLECTOR_ENABLED}


@app.get('/api/events')
def events(q: str = '', category: str = '', watched: bool = False, limit: int = 150, offset: int = 0,
           include_archived: bool = False, with_total: bool = False):
    return event_list(q[:100], category[:30], watched, max(1, min(limit, 300)), max(0, offset), include_archived,
                      with_total=with_total)


@app.get('/api/events/{event_id}')
def event_detail(event_id: int):
    event = require_event(event_id)
    event['keywords'] = json.loads(event['keywords'])
    event['board_layout'] = json.loads(event['board_layout'])
    docs = rows('SELECT d.*,s.name source_name,s.kind source_kind FROM visible_documents d JOIN sources s ON s.id=d.source_id WHERE d.event_id=? AND d.duplicate_of IS NULL ORDER BY COALESCE(d.published_at,d.collected_at),d.id', (event_id,))
    for d in docs:
        d['date_only'] = d['source_kind'] in ('dated_links', 'piyao')
    revisions = rows('SELECT * FROM revisions WHERE event_id=? ORDER BY id DESC LIMIT 30', (event_id,))
    claims = rows('SELECT * FROM claims WHERE event_id=? ORDER BY id DESC', (event_id,))
    for r in revisions:
        r['content'] = json.loads(r['content'])
        r['evidence_ids'] = json.loads(r['evidence_ids'])
        r['stale'] = not set(r['evidence_ids']).issubset({d['id'] for d in docs})
    for cl in claims:
        cl['evidence_ids'] = json.loads(cl['evidence_ids'])
        cl['history'] = rows('SELECT * FROM claim_history WHERE claim_id=? ORDER BY id DESC', (cl['id'],))
    return {**event, 'documents': docs, 'research': event_research(docs,claims), 'revisions': revisions, 'claims': claims,
            'changes': rows('SELECT * FROM event_changes WHERE event_id=? ORDER BY id DESC', (event_id,)),
            'tasks': [unpack_task(t) for t in rows('SELECT * FROM visible_tasks WHERE event_id=? ORDER BY created_at DESC LIMIT 15', (event_id,))]}


class WatchInput(BaseModel):
    watched: bool
    interval: int = Field(default=1800, ge=300, le=86400)


@app.patch('/api/events/{event_id}/watch')
def watch(event_id: int, data: WatchInput):
    require_event(event_id)
    with connection() as c:
        c.execute('UPDATE events SET watched=?,watch_interval=? WHERE id=?', (int(data.watched), data.interval, event_id))
    return {'ok': True}


class BoardPosition(BaseModel):
    x: float = Field(ge=0, le=20000)
    y: float = Field(ge=0, le=20000)


class BoardInput(BaseModel):
    positions: dict[str, BoardPosition] = Field(max_length=300)


@app.patch('/api/events/{event_id}/board')
def save_board(event_id: int, data: BoardInput):
    require_event(event_id)
    allowed = {str(d['id']) for d in rows('SELECT id FROM visible_documents WHERE event_id=?', (event_id,))}
    if not set(data.positions).issubset(allowed):
        raise HTTPException(422, '白板节点必须来自当前事件')
    with connection() as c:
        c.execute('UPDATE events SET board_layout=? WHERE id=?', (encode({k: v.model_dump() for k, v in data.positions.items()}), event_id))
    return {'ok': True}


class SplitInput(BaseModel):
    title: str = Field(min_length=4, max_length=300)
    document_ids: list[int] = Field(min_length=1, max_length=100)


@app.post('/api/events/{event_id}/split')
def split_event(event_id: int, data: SplitInput):
    require_event(event_id)
    with connection() as c:
        c.execute('BEGIN IMMEDIATE')
        if c.execute("SELECT 1 FROM tasks WHERE event_id=? AND status IN ('queued','running')", (event_id,)).fetchone():
            raise HTTPException(409, '事件任务仍在运行，请结束后再调整材料归属')
        docs = c.execute('SELECT id FROM visible_documents WHERE event_id=? AND duplicate_of IS NULL', (event_id,)).fetchall()
        allowed = {d['id'] for d in docs}
        selected = set(data.document_ids)
        if not selected.issubset(allowed) or selected == allowed:
            raise HTTPException(422, '请选择当前事件的部分材料，至少保留一条原始材料')
        for cl in c.execute('SELECT evidence_ids FROM claims WHERE event_id=?', (event_id,)):
            if selected & set(json.loads(cl['evidence_ids'])):
                raise HTTPException(422, '所选材料正被主张引用，请先调整当前主张的证据关联')
        timestamp = now()
        new_id = c.execute('INSERT INTO events(id,title,category,keywords,first_seen,last_seen) VALUES(?,?,?,?,?,?)', (next_record_id(c,'events'),data.title, classify(data.title), encode(keywords(data.title)), timestamp, timestamp)).lastrowid
        for did in selected:
            c.execute('UPDATE documents SET event_id=? WHERE id=? OR duplicate_of=?', (new_id, did, did))
        note = f'人工拆分材料 {sorted(selected)} 至事件 #{new_id}；历史分析保留，证据范围不符的版本标记为过期'
        c.execute('INSERT INTO event_changes(event_id,related_event_id,kind,created_at,note) VALUES(?,?,?,?,?)', (event_id, new_id, 'split', timestamp, note))
        c.execute('INSERT INTO event_changes(event_id,related_event_id,kind,created_at,note) VALUES(?,?,?,?,?)', (new_id, event_id, 'split_from', timestamp, f'从事件 #{event_id} 人工拆分建立'))
    return {'event_id': new_id}


class MergeInput(BaseModel):
    target_event_id: int


@app.post('/api/events/{event_id}/merge')
def merge_event(event_id: int, data: MergeInput):
    require_event(event_id)
    require_event(data.target_event_id)
    if event_id == data.target_event_id:
        raise HTTPException(422, '不能归并到自身')
    with connection() as c:
        c.execute('BEGIN IMMEDIATE')
        if c.execute("SELECT 1 FROM tasks WHERE event_id IN (?,?) AND status IN ('queued','running')", (event_id, data.target_event_id)).fetchone():
            raise HTTPException(409, '相关事件任务仍在运行，请结束后再归并')
        if not c.execute('SELECT 1 FROM visible_documents WHERE event_id=?', (event_id,)).fetchone():
            raise HTTPException(422, '源事件已没有材料，请刷新事件列表')
        for table in ('documents', 'claims', 'revisions', 'tasks'):
            c.execute(f'UPDATE {table} SET event_id=? WHERE event_id=?', (data.target_event_id, event_id))
        c.execute('UPDATE events SET watched=0,status=? WHERE id=?', (f'已并入 #{data.target_event_id}', event_id))
        c.execute('UPDATE events SET last_seen=? WHERE id=?', (now(), data.target_event_id))
        note = f'人工将事件 #{event_id} 的材料、主张、任务及分析版本归并至 #{data.target_event_id}；保留原事件记录'
        for eid, related in ((event_id, data.target_event_id), (data.target_event_id, event_id)):
            c.execute('INSERT INTO event_changes(event_id,related_event_id,kind,created_at,note) VALUES(?,?,?,?,?)', (eid, related, 'merge', now(), note))
    return {'event_id': data.target_event_id}


@app.get('/api/graph')
def graph(include: str = ''):
    return evidence_graph(included=included_events(include))


@app.get('/api/sources')
def sources():
    data = rows("SELECT * FROM sources WHERE kind NOT IN ('manual','external') ORDER BY category,id")
    timestamp = datetime.now(TZ)
    for s in data:
        s['stale'] = not s['last_success'] or (timestamp-datetime.fromisoformat(s['last_success'])).total_seconds() > s['interval_seconds']*2
        s['content_age_hours'] = round((timestamp-datetime.fromisoformat(s['latest_published'])).total_seconds()/3600, 1) if s['latest_published'] else None
        s['content_stale'] = s['content_age_hours'] is not None and s['content_age_hours'] > 48
        counts = one('SELECT COUNT(*) total,SUM(d.content_kind=\'fulltext\') fulltext FROM document_sources ds JOIN visible_documents d ON d.id=ds.document_id WHERE ds.source_id=?', (s['id'],))
        s.update(counts)
        recent = one("SELECT COUNT(*) attempts,SUM(status='success') successes FROM source_runs WHERE source_id=? AND started_at>?", (s['id'], (timestamp-timedelta(hours=72)).isoformat()))
        s['success_rate'] = round(100*recent['successes']/recent['attempts']) if recent['attempts'] else None
    return data


class SourceInput(BaseModel):
    enabled: bool
    interval_seconds: int = Field(ge=120, le=86400)


@app.patch('/api/sources/{source_id}')
def update_source(source_id: str, data: SourceInput):
    if not one('SELECT id FROM sources WHERE id=?', (source_id,)):
        raise HTTPException(404, '来源不存在')
    with connection() as c:
        c.execute('UPDATE sources SET enabled=?,interval_seconds=? WHERE id=?', (int(data.enabled), data.interval_seconds, source_id))
    return {'ok': True}


class CollectInput(BaseModel):
    source_ids: list[str] | None = None


@app.post('/api/collect')
async def trigger_collect(data: CollectInput):
    # Manual refresh respects a minimum cooldown to protect sources from repeated clicks.
    allowed = rows("SELECT id,last_attempt FROM sources WHERE enabled=1 AND kind NOT IN ('manual','external')")
    ids = [s['id'] for s in allowed if (data.source_ids is None or s['id'] in data.source_ids)
           and (not s['last_attempt'] or (datetime.now(TZ)-datetime.fromisoformat(s['last_attempt'])).total_seconds() >= 120)]
    if not ids:
        raise HTTPException(429, '来源处于120秒刷新冷却中，请稍后重试')
    task_id = create_task('collect')
    launch(collect(task_id, ids))
    return {'task_id': task_id}


class AgentInput(BaseModel):
    kind: str = Field(default='brief', pattern='^(brief|question|verify|followup)$')
    question: str = Field(default='', max_length=800)


@app.post('/api/events/{event_id}/agent')
async def agent(event_id: int, data: AgentInput):
    require_event(event_id)
    active = one("SELECT id FROM tasks WHERE event_id=? AND status IN ('queued','running')", (event_id,))
    if active:
        return {'task_id': active['id'], 'reused': True}
    task_id = create_task(data.kind, event_id, data.question)
    launch(follow_event(task_id, event_id) if data.kind == 'followup' else run_agent(task_id, event_id, data.kind, data.question))
    return {'task_id': task_id}


@app.get('/api/tasks')
def tasks():
    return [unpack_task(t) for t in rows('SELECT t.*,e.title event_title FROM visible_tasks t LEFT JOIN visible_events e ON e.id=t.event_id ORDER BY t.created_at DESC,t.id DESC LIMIT 80')]


@app.get('/api/tasks/{task_id}')
def task(task_id: str):
    t = one('SELECT * FROM visible_tasks WHERE id=?', (task_id,))
    if not t:
        raise HTTPException(404, '任务不存在')
    return unpack_task(t)


class ImportInput(BaseModel):
    title: str = Field(min_length=4, max_length=300)
    url: str = Field(max_length=2000)
    content: str = Field(default='', max_length=50000)
    published_at: str | None = None
    event_id: int | None = None


@app.post('/api/import')
def import_material(data: ImportInput):
    if not valid_link(data.url):
        raise HTTPException(422, '请提供有效的 http(s) 原文链接')
    if data.published_at:
        try:
            dt = datetime.fromisoformat(data.published_at)
            data.published_at = (dt.replace(tzinfo=TZ) if dt.tzinfo is None else dt.astimezone(TZ)).isoformat()
        except ValueError:
            raise HTTPException(422, '发布时间格式无效')
    if data.event_id is not None:
        require_event(data.event_id)
    added, touched = ingest('manual', [Item(data.title, data.url, data.content, 'manual' if data.content else 'headline', data.published_at)], data.event_id)
    return {'added': added, 'event_ids': [data.event_id] if data.event_id else list(touched)}


CLAIM_STATUSES = ('待核验', '证据不足', '存在冲突', '有证据支持', '有证据反驳')


class ClaimInput(BaseModel):
    statement: str = Field(min_length=4, max_length=1000)
    status: str = '待核验'
    note: str = Field(default='', max_length=3000)
    evidence_ids: list[int] = Field(default_factory=list, max_length=30)


def validate_claim(event_id, data):
    if data.status not in CLAIM_STATUSES:
        raise HTTPException(422, '核验状态无效')
    valid = {d['id'] for d in rows('SELECT id FROM visible_documents WHERE event_id=?', (event_id,))}
    if not set(data.evidence_ids).issubset(valid):
        raise HTTPException(422, '证据必须属于当前事件')
    if data.status in ('有证据支持', '有证据反驳') and not data.evidence_ids:
        raise HTTPException(422, '支持或反驳结论必须关联证据')


@app.post('/api/events/{event_id}/claims')
def create_claim(event_id: int, data: ClaimInput):
    require_event(event_id)
    validate_claim(event_id, data)
    with connection() as c:
        cid = c.execute('INSERT INTO claims(event_id,statement,status,note,evidence_ids,updated_at) VALUES(?,?,?,?,?,?)', (event_id, data.statement, data.status, data.note, encode(data.evidence_ids), now())).lastrowid
        c.execute('INSERT INTO claim_history(claim_id,created_at,status,note,evidence_ids) VALUES(?,?,?,?,?)', (cid, now(), data.status, data.note, encode(data.evidence_ids)))
    return {'id': cid}


@app.patch('/api/claims/{claim_id}')
def update_claim(claim_id: int, data: ClaimInput):
    existing = one('SELECT * FROM claims WHERE id=?', (claim_id,))
    if not existing:
        raise HTTPException(404, '主张不存在')
    validate_claim(existing['event_id'], data)
    with connection() as c:
        c.execute('UPDATE claims SET statement=?,status=?,note=?,evidence_ids=?,updated_at=? WHERE id=?', (data.statement, data.status, data.note, encode(data.evidence_ids), now(), claim_id))
        c.execute('INSERT INTO claim_history(claim_id,created_at,status,note,evidence_ids) VALUES(?,?,?,?,?)', (claim_id, now(), data.status, data.note, encode(data.evidence_ids)))
    return {'ok': True}


@app.post('/api/documents/{document_id}/fetch')
async def fetch_document(document_id: int):
    doc = one('SELECT * FROM visible_documents WHERE id=?', (document_id,))
    if not doc:
        raise HTTPException(404, '材料不存在')
    if doc['source_id'] == 'manual':
        raise HTTPException(400, '补录链接不自动访问，请直接补录正文')
    allowed = ('people.com.cn', 'people.cn', 'chinanews.com.cn', 'chinanews.com', 'piyao.org.cn', '36kr.com', 'news.cn', 'guancha.cn', 'jiemian.com', 'ithome.com')
    url = doc['url']
    async with httpx.AsyncClient(timeout=25, trust_env=False, proxy=config.PROXY, follow_redirects=False) as client:
        for _ in range(4):
            parsed = urlparse(url)
            host = parsed.hostname or ''
            if parsed.scheme not in ('http', 'https') or parsed.username or parsed.port not in (None, 80, 443) or not any(host == h or host.endswith('.'+h) for h in allowed):
                raise HTTPException(400, '此来源暂不支持自动正文获取，请打开原文或手动补录')
            addresses = await asyncio.to_thread(socket.getaddrinfo, host, None)
            if any(not ipaddress.ip_address(a[4][0]).is_global for a in addresses):
                raise HTTPException(400, '拒绝访问非公网地址')
            try:
                response = await client.get(url)
            except httpx.HTTPError:
                raise HTTPException(502, '正文来源网络访问失败')
            if response.is_redirect:
                url = urljoin(url, response.headers.get('location', ''))
                continue
            if response.status_code >= 400:
                raise HTTPException(502, f'正文来源返回 HTTP {response.status_code}')
            if len(response.content) > 5_000_000:
                raise HTTPException(400, '原文超过5MB上限')
            soup = BeautifulSoup(decode(response.content), 'html.parser')
            for elem in soup.select('script,style,nav,footer,header'):
                elem.decompose()
            candidates = [soup.select_one(sel) for sel in ('#conmm', '.content_text', '#content', '.left_zw', '.rm_txt_con', '.article-content', '.article-content-container', '.main-aticle', '.content-article', '#paragraph', '.news_txt', '.post_content', 'article')]
            body = next((x for x in candidates if x and len(x.get_text(strip=True)) >= 100), None)
            if not body:
                raise HTTPException(422, '无法可靠定位正文，未将页面导航当成新闻正文')
            content = body.get_text('\n', strip=True)[:50000]
            with connection() as c:
                c.execute('INSERT INTO document_versions(document_id,captured_at,content,content_hash) VALUES(?,?,?,?)', (document_id, now(), content, hashlib.sha256(content.encode()).hexdigest()))
                c.execute("UPDATE documents SET content=?,content_kind='fulltext' WHERE id=?", (content, document_id))
            return {'ok': True, 'characters': len(content)}
    raise HTTPException(502, '原文重定向次数过多')


@app.get('/api/settings')
def settings():
    pool = model_pool.settings()
    default = model_pool.default_profile(pool)
    return {'budget': budget(pool), 'collector_enabled': config.COLLECTOR_ENABLED, 'api_token_required': bool(config.API_TOKEN),
            'model_pool': pool, 'llm_base_url': default['base_url'] if default else '',
            'llm_model': default['model'] if default else '', 'has_llm_key': bool(default and default['has_key']),
            'outbound_proxy_configured': bool(config.PROXY), 'max_output_tokens': config.MAX_OUTPUT,
            'deployment': 'Windows 后端 / 可独立部署的静态前端', 'capabilities': {'web_search': False, 'social_browser_collectors': collectors.crawler_python().exists(), 'proxy_pool': False}}


class SettingsInput(BaseModel):
    daily_budget: int = Field(ge=1000, le=10000000)
    task_budget: int = Field(ge=1000, le=100000)
    llm_base_url: str = Field(default='', max_length=500)
    llm_model: str = Field(default='', max_length=100)
    llm_api_key: SecretStr = SecretStr('')
    collector_enabled: bool = True
    model_pool: PoolInput | None = None


@app.exception_handler(RequestValidationError)
async def handle_request_validation(request: Request, exc: RequestValidationError):
    if request.url.path == '/api/settings' and request.method == 'PATCH':
        return JSONResponse(status_code=422, content={'detail': '设置格式有误，请检查预算和各组模型配置'})
    return await request_validation_exception_handler(request, exc)


@app.patch('/api/settings')
def save_settings(data: SettingsInput):
    if data.task_budget > data.daily_budget:
        raise HTTPException(422, '单任务预算不能超过每日预算')
    try:
        if data.model_pool is not None:
            model_pool.save(data.model_pool)
        elif data.model_fields_set.intersection({'llm_base_url', 'llm_model', 'llm_api_key'}):
            model_pool.save_default(data.llm_base_url if 'llm_base_url' in data.model_fields_set else None,
                                    data.llm_model if 'llm_model' in data.model_fields_set else None, data.llm_api_key)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from None
    values = {'DAILY_TOKEN_BUDGET': str(data.daily_budget), 'PER_TASK_TOKEN_BUDGET': str(data.task_budget),
              'COLLECTOR_ENABLED': str(data.collector_enabled).lower()}
    for k, v in values.items():
        set_key(config.ROOT / '.env', k, v)
    config.DAILY_BUDGET, config.TASK_BUDGET = data.daily_budget, data.task_budget
    config.COLLECTOR_ENABLED = data.collector_enabled
    return {'ok': True, 'budget': budget()}


@app.get('/api/snapshot')
def snapshot():
    data=dashboard()
    return {'generated_at':now(),'dashboard':{k:data[k] for k in ('time','stats','trend','distribution','sources','budget','collector_enabled')},'read_only':True}


app.include_router(extension_router)
app.include_router(library_router)
app.include_router(observatory_router)
app.include_router(campaigns.router)
app.include_router(management_router)
app.include_router(history_router)
app.include_router(workbench_router)

dist = config.ROOT / 'frontend' / 'dist'
if dist.exists():
    # Windows registry associations can report .js as text/plain, which browsers
    # reject for ES modules. Set an explicit portable MIME type.
    mimetypes.add_type('text/javascript', '.js')
    mimetypes.add_type('text/javascript', '.mjs')
    app.mount('/', StaticFiles(directory=str(dist), html=True), name='frontend')
