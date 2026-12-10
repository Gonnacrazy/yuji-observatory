import asyncio
import hashlib
import json
import logging
import re
import time
import uuid
from collections import Counter
from datetime import datetime, timedelta
from difflib import SequenceMatcher
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import jieba

from .db import next_record_id, TZ, connection, encode, now, one, rows
from .sources import Item, fetch_source

jieba.setLogLevel(logging.ERROR)
STOP = {'中国', '我国', '今天', '今日', '最新', '这个', '那个', '一个', '有关', '进行', '表示', '发布', '记者', '消息', '视频', '新闻', '如何', '什么', '已经', '我们', '他们', '回应', '网友', '出现', '开始', '全国'}
CATEGORIES = {
    '科技产业': ['人工智能', '芯片', '科技', '机器人', 'AI', '算力', '互联网', '手机', '航天'],
    '消费民生': ['消费', '商场', '食品', '商家', '价格', '停业', '门店', '产品', '投诉', '娃哈哈'],
    '公共服务': ['学校', '教育', '医院', '医疗', '交通', '地铁', '政策', '就业', '法律'],
    '社会热点': ['警方', '事故', '案件', '辟谣', '谣言', '火灾', '救援', '游客', '天气'],
    '经济观察': ['经济', '股市', 'A股', '金融', '企业', '出口', '投资', '市场', '银行'],
}
collect_lock = asyncio.Lock()
source_locks: dict[str, asyncio.Lock] = {}


def keywords(title: str) -> list[str]:
    return list(dict.fromkeys(w for w in jieba.lcut(title) if len(w.strip()) >= 2 and w not in STOP and re.search(r'[\u4e00-\u9fffA-Za-z]', w)))[:12]


def category(title: str) -> str:
    scores = {name: sum(word in title for word in words) for name, words in CATEGORIES.items()}
    best = max(scores, key=scores.get)
    return best if scores[best] else '综合资讯'


def canonical_url(url: str) -> str:
    p = urlsplit(url)
    query = [(k, v) for k, v in parse_qsl(p.query, keep_blank_values=True)
             if k in ('wd', 'q', 'id', 'article_id') or not (k.startswith('utm_') or k in ('from', 'source', 'spm', 'sa', 'rsv_dl', 'log_pb'))]
    return urlunsplit((p.scheme.lower(), p.netloc.lower(), p.path.rstrip('/'), urlencode(query), ''))


def compatible_subjects(first: str, second: str) -> bool:
    # Similar job titles or institutional suffixes must not merge different actors.
    pattern = r'^(.{2,18}?)(?:当选|出任|获任|辞任|离任|宣布|回应|辟谣|否认)'
    a, b = re.match(pattern, first), re.match(pattern, second)
    if a and b:
        subject_a = re.sub(r'[^\w]', '', a[1])
        subject_b = re.sub(r'[^\w]', '', b[1])
        return subject_a == subject_b
    return True


def match_event(c, title: str, terms: list[str]) -> int | None:
    previous=c.execute('SELECT id FROM events WHERE archived_at IS NOT NULL AND deleted_at IS NULL AND title=? ORDER BY id LIMIT 1',(title,)).fetchone()
    if previous:
        return previous['id']
    normalized = re.sub(r'[^\w]', '', title).lower()
    candidates = c.execute('SELECT id,title,keywords FROM events WHERE deleted_at IS NULL AND last_seen>? ORDER BY last_seen DESC LIMIT 1200',
                           ((datetime.now(TZ) - timedelta(days=7)).isoformat(),)).fetchall()
    best_id, best_score = None, 0.0
    for e in candidates:
        if not compatible_subjects(title, e['title']):
            continue
        old = re.sub(r'[^\w]', '', e['title']).lower()
        sequence = SequenceMatcher(None, normalized, old).ratio()
        overlap = set(terms) & set(json.loads(e['keywords']))
        # Conservative title similarity; shared broad topics alone never merge events.
        if normalized == old or (sequence >= .68 and len(overlap) >= 2):
            if sequence > best_score:
                best_id, best_score = e['id'], sequence
    return best_id


def ingest(source_id: str, items: list[Item], forced_event_id: int | None = None, *,
           observed_ids: set[int] | None = None) -> tuple[int, set[int]]:
    added, touched = 0, set()
    timestamp = now()
    with connection() as c:
        c.execute('BEGIN IMMEDIATE')
        for item in items:
            url = canonical_url(item.url)
            fingerprint = hashlib.sha256((url + '|' + item.title.strip()).encode()).hexdigest()
            if c.execute('SELECT 1 FROM suppressed_material WHERE fingerprint=?',(fingerprint,)).fetchone():
                continue
            old = c.execute('SELECT id,event_id,deleted_at FROM documents WHERE duplicate_of IS NULL AND ((url=? AND title=?) OR fingerprint=?) ORDER BY id LIMIT 1', (url, item.title.strip(), fingerprint)).fetchone()
            if old and (old['deleted_at'] or not c.execute('SELECT 1 FROM events WHERE deleted_at IS NULL AND id=?', (old['event_id'],)).fetchone()):
                continue
            if old:
                c.execute('INSERT INTO document_sources(document_id,source_id,first_seen,last_seen) VALUES(?,?,?,?) ON CONFLICT(document_id,source_id) DO UPDATE SET last_seen=excluded.last_seen', (old['id'], source_id, timestamp, timestamp))
                c.execute('UPDATE documents SET last_seen=?,rank=?,raw_heat=? WHERE id=?', (timestamp, item.rank, item.raw_heat, old['id']))
                if item.rank is not None:
                    c.execute('INSERT INTO observations(document_id,observed_at,rank,raw_heat) VALUES(?,?,?,?)', (old['id'], timestamp, item.rank, item.raw_heat))
                if observed_ids is not None:
                    observed_ids.add(old['id'])
                continue
            terms = keywords(item.title)
            event_id = forced_event_id if forced_event_id is not None else match_event(c, item.title, terms)
            if event_id is None:
                event_id = c.execute('INSERT INTO events(id,title,category,keywords,first_seen,last_seen) VALUES(?,?,?,?,?,?)',
                                     (next_record_id(c,'events'),item.title, category(item.title), encode(terms), timestamp, timestamp)).lastrowid
            else:
                c.execute('UPDATE events SET last_seen=? WHERE id=?', (timestamp, event_id))
            archived = 0
            cursor = c.execute('INSERT INTO documents(id,source_id,event_id,title,url,content,content_kind,published_at,collected_at,last_seen,fingerprint,rank,raw_heat,archived) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                               (next_record_id(c,'documents'),source_id, event_id, item.title, url, item.content, item.content_kind, item.published_at, timestamp, timestamp, fingerprint, item.rank, item.raw_heat, archived))
            if item.rank is not None:
                c.execute('INSERT INTO observations(document_id,observed_at,rank,raw_heat) VALUES(?,?,?,?)', (cursor.lastrowid, timestamp, item.rank, item.raw_heat))
            c.execute('INSERT INTO document_sources(document_id,source_id,first_seen,last_seen) VALUES(?,?,?,?)', (cursor.lastrowid, source_id, timestamp, timestamp))
            if observed_ids is not None:
                observed_ids.add(cursor.lastrowid)
            added += 1
            touched.add(event_id)
    return added, touched


def add_step(task_id: str, role: str, message: str, status='done', *, source_total=None):
    with connection() as c:
        task = c.execute('SELECT steps FROM tasks WHERE id=?', (task_id,)).fetchone()
        steps = json.loads(task['steps'])
        step = {'role': role, 'message': message, 'status': status, 'time': now()}
        if source_total is not None:
            step['source_total'] = source_total
        steps.append(step)
        c.execute('UPDATE tasks SET steps=? WHERE id=?', (encode(steps), task_id))


def create_task(kind: str, event_id: int | None = None, question='') -> str:
    task_id = uuid.uuid4().hex[:16]
    with connection() as c:
        c.execute('INSERT INTO tasks(id,event_id,kind,status,created_at,question) VALUES(?,?,?,?,?,?)',
                  (task_id, event_id, kind, 'queued', now(), question))
    return task_id


async def collect_source(source, task_id=None, *, fetch=None, observed_ids=None):
    async with source_locks.setdefault(source['id'], asyncio.Lock()):
        started, clock = now(), time.monotonic()
        with connection() as c:
            c.execute('UPDATE sources SET last_attempt=? WHERE id=?', (started, source['id']))
        try:
            items = await (fetch or fetch_source)(source)
            added, _ = await asyncio.to_thread(ingest, source['id'], items, observed_ids=observed_ids)
            published = max((i.published_at for i in items if i.published_at), default=None)
            with connection() as c:
                c.execute("UPDATE sources SET status='healthy',last_success=?,latest_published=?,error=NULL,fetched_count=?,new_count=?,latency_ms=? WHERE id=?",
                          (now(), published, len(items), added, int((time.monotonic()-clock)*1000), source['id']))
                c.execute('INSERT INTO source_runs(source_id,started_at,finished_at,status,fetched,added) VALUES(?,?,?,?,?,?)', (source['id'], started, now(), 'success', len(items), added))
            if task_id:
                add_step(task_id, '采集器', f"{source['name']}：读取 {len(items)} 条，新增 {added} 条")
            return {'source': source['name'], 'added': added, 'fetched': len(items), 'ok': True}
        except Exception as exc:
            # Avoid logging URLs containing credentials or provider response bodies.
            error = f'HTTP {exc.response.status_code}' if hasattr(exc, 'response') else str(exc)[:180]
            with connection() as c:
                c.execute("UPDATE sources SET status='error',error=?,new_count=0,latency_ms=? WHERE id=?", (error, int((time.monotonic()-clock)*1000), source['id']))
                c.execute('INSERT INTO source_runs(source_id,started_at,finished_at,status,fetched,added,error) VALUES(?,?,?,?,?,?,?)', (source['id'], started, now(), 'error', 0, 0, error))
            if task_id:
                add_step(task_id, '采集器', f"{source['name']}：{error}", 'error')
            return {'source': source['name'], 'added': 0, 'fetched': 0, 'ok': False, 'error': error}


async def collect(task_id: str, source_ids: list[str] | None = None, due_only=False):
    if collect_lock.locked():
        with connection() as c:
            c.execute("UPDATE tasks SET status='completed',finished_at=?,result=? WHERE id=?", (now(), encode({'message': '已有采集任务运行，本次合并等待下一轮'}), task_id))
        return
    async with collect_lock:
        with connection() as c:
            c.execute("UPDATE tasks SET status='running' WHERE id=?", (task_id,))
        sources = rows("SELECT * FROM sources WHERE enabled=1 AND kind NOT IN ('manual','external')")
        if source_ids is not None:
            sources = [s for s in sources if s['id'] in source_ids]
        if due_only:
            timestamp = datetime.now(TZ)
            sources = [s for s in sources if not s['last_attempt'] or (timestamp - datetime.fromisoformat(s['last_attempt'])).total_seconds() >= s['interval_seconds']]
        add_step(task_id, '调度器', f'启动 {len(sources)} 个来源；纯程序采集，不调用大模型',
                 source_total=len(sources))
        semaphore = asyncio.Semaphore(3)

        async def run(source):
            async with semaphore:
                return await collect_source(source, task_id)

        results = await asyncio.gather(*(run(s) for s in sources))
        with connection() as c:
            c.execute('UPDATE tasks SET status=?,finished_at=?,result=? WHERE id=?',
                      ('completed' if all(r['ok'] for r in results) else 'partial', now(), encode({'sources': results, 'added': sum(r['added'] for r in results)}), task_id))
        add_step(task_id, '调度器', '采集完成；失败来源单独记录，未生成模拟数据')


def event_list(q='', cat='', watched=False, limit=150, offset=0, include_archived=False, *, with_total=False):
    clauses, args = ['1=1'], []
    if q:
        clauses.append('''(instr(lower(e.title),lower(?)) OR instr(lower(e.keywords),lower(?)) OR CAST(e.id AS TEXT)=? OR EXISTS (SELECT 1 FROM visible_documents hit WHERE hit.event_id=e.id AND instr(lower(hit.title || ' ' || hit.content),lower(?))))''')
        args.extend([q, q, q.removeprefix('#'), q])
    if cat:
        clauses.append('e.category=?')
        args.append(cat)
    if watched:
        clauses.append('e.watched=1')
    archived = '1=1' if include_archived else 'd.archived=0'
    matches = f'''FROM visible_events e JOIN visible_documents d
        ON d.event_id=e.id AND {archived} AND d.duplicate_of IS NULL
        JOIN sources s ON s.id=d.source_id WHERE {' AND '.join(clauses)}'''
    query = f'''SELECT e.*, COUNT(d.id) document_count, COUNT(DISTINCT d.source_id) source_count,
        MIN(d.rank) best_rank, GROUP_CONCAT(DISTINCT s.name) source_names,
        (SELECT COUNT(*) FROM claims cl WHERE cl.event_id=e.id) claim_count
        {matches} GROUP BY e.id
        ORDER BY e.watched DESC, source_count DESC, (best_rank IS NULL), best_rank, e.last_seen DESC,e.id DESC LIMIT ? OFFSET ?'''
    if with_total:
        with connection() as c:
            c.execute('BEGIN')
            total = c.execute(f'SELECT COUNT(DISTINCT e.id) {matches}', args).fetchone()[0]
            data = [dict(row) for row in c.execute(query, (*args, limit, offset))]
    else:
        data = rows(query, (*args, limit, offset))
    for e in data:
        e['keywords'] = json.loads(e['keywords'])
        e['attention'] = min(100, (61-e['best_rank']) if e['best_rank'] is not None else 10 + e['document_count'] * 3)
    return {'items': data, 'total': total} if with_total else data


def graph_data():
    events = event_list(limit=45)
    counts = Counter(k for e in events for k in e['keywords'])
    topics = [k for k, v in counts.most_common(20) if v >= 2]
    nodes, links = [], []
    for e in events:
        nodes.append({'id': f"e{e['id']}", 'name': e['title'], 'type': 'event', 'event_id': e['id'], 'category': e['category'], 'value': e['attention']})
        for k in e['keywords']:
            if k in topics:
                links.append({'source': f"e{e['id']}", 'target': f't:{k}', 'relation': '标题关键词共现'})
    for k in topics:
        nodes.append({'id': f't:{k}', 'name': k, 'type': 'topic', 'value': counts[k] * 5})
    return {'nodes': nodes, 'links': links, 'note': '基于标题分词的共现关系；不代表因果或真实转发链'}
