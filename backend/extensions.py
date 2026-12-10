import asyncio
from datetime import date, datetime, timedelta
from typing import Literal
from urllib.parse import urlparse

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field, field_validator

from . import collectors, messaging
from . import patrol, patrol_work
from .db import TZ, connection, encode, now, one, rows
from .intelligence import daily_report, evidence_graph, focus_events

router = APIRouter(prefix='/api')


@router.get('/patrol')
def patrol_status(include_latest: bool=True):
    return patrol_work.status(include_latest)


def _clean_terms(values):
    values = list(dict.fromkeys(v.strip() for v in values if v.strip()))
    if any(not 2 <= len(v) <= 35 or ',' in v or '，' in v for v in values):
        raise ValueError('每个检索词应为2至35字')
    return values


class CustomPatrolTopic(BaseModel):
    name: str = Field(min_length=1,max_length=40)
    terms: list[str] = Field(min_length=1,max_length=12)

    @field_validator('name',mode='before')
    @classmethod
    def trim_name(cls,value):
        return value.strip() if isinstance(value,str) else value

    @field_validator('terms')
    @classmethod
    def clean_topic_terms(cls,values):
        terms = _clean_terms(values)
        if not terms:
            raise ValueError('请为自定义主题填写至少一个检索词')
        return terms


class PatrolInput(BaseModel):
    enabled: bool = False
    name: str = Field(default='',max_length=80)
    topics: list[str] = Field(default_factory=list,max_length=6)
    custom_topics: list[CustomPatrolTopic] = Field(default_factory=list,max_length=6)
    keywords: list[str] = Field(default_factory=list,max_length=12)
    keyword_mode: Literal['any','all'] = 'any'
    platforms: list[str] = Field(max_length=3)
    source_ids: list[str] = Field(default_factory=list,max_length=100)
    interval_seconds: int = Field(default=7200,ge=3600,le=86400)
    max_items: int = Field(default=10,ge=5,le=15)


    @field_validator('keywords')
    @classmethod
    def clean_keywords(cls, values):
        return _clean_terms(values)

    @field_validator('name',mode='before')
    @classmethod
    def trim_patrol_name(cls,value):
        return value.strip() if isinstance(value,str) else value


def validate_patrol(data):
    if not (data.topics or data.custom_topics or data.keywords) or not set(data.topics).issubset(patrol.TOPICS) or not set(data.platforms).issubset({'xhs','wb','dy'}):
        raise HTTPException(422,'请选择公共事件主题或填写检索词，并检查所选平台')
    if len({t.name for t in data.custom_topics})!=len(data.custom_topics):
        raise HTTPException(422,'自定义主题名称不能重复')
    if not set(data.source_ids).issubset({s['id'] for s in patrol_work.public_sources()}):
        raise HTTPException(422,'部分公开来源不存在，请刷新后重新选择')


@router.patch('/patrol')
def configure_patrol(data:PatrolInput):
    validate_patrol(data)
    with connection() as c:
        patrol_work.save_conditions(c,data)
    return {'ok':True}


class PatrolRunInput(BaseModel):
    conditions: PatrolInput | None = None
    assess: bool = True
    report: bool = False


@router.post('/patrol/run', status_code=202)
async def run_patrol(data: PatrolRunInput | None=None):
    data = data or PatrolRunInput()
    if data.conditions:
        validate_patrol(data.conditions)
    job = patrol_work.enqueue('manual',assess=data.assess,report=data.report,conditions=data.conditions)
    if not job:
        raise HTTPException(409,'已有巡查任务在排队或执行，可查看任务状态')
    return job


@router.post('/patrol/plans', status_code=202)
async def start_patrol_plan(data: PatrolInput):
    validate_patrol(data)
    return patrol_work.start_plan(data)


@router.post('/patrol/plans/{pid}/stop')
async def stop_patrol_plan(pid: int):
    if not patrol_work.stop_plan(pid):
        raise HTTPException(409,'巡查任务已经关闭')
    return {'ok':True}


@router.post('/patrol/plans/{pid}/sampling/{action}')
async def change_patrol_sampling(pid: int,action: Literal['pause','resume']):
    state=patrol_work.set_plan_pause(pid,action=='pause')
    if state is None:
        raise HTTPException(409,'巡查任务已关闭或不存在')
    if action=='resume' and state=='pausing':
        raise HTTPException(409,'正在结束当前采集，请稍后继续')
    return {'status':state}


@router.get('/patrol/plans/{pid}')
def patrol_plan_details(pid: int):
    data = patrol_work.plan_details(pid)
    if data is None:
        raise HTTPException(404,'巡查任务不存在')
    return data


@router.delete('/patrol/plans/{pid}')
async def delete_patrol_plan(pid: int):
    result=patrol_work.delete_plan(pid)
    if result is None:
        raise HTTPException(404,'巡查任务不存在')
    return {'status':result}


@router.get('/patrol/collections')
def patrol_collections():
    return patrol_work.collections()


@router.get('/patrol/collections/{pid}')
def patrol_collection(pid: int, q: str=Query('',max_length=120), page: int=Query(1,ge=1)):
    data = patrol_work.collection_events(pid,q.strip(),page)
    if data is None:
        raise HTTPException(404,'巡查集合不存在')
    return data


@router.delete('/patrol/collections/{pid}/events/{event_id}')
def remove_patrol_event(pid: int,event_id: int):
    if not patrol_work.remove_events(pid,[event_id]):
        raise HTTPException(404,'此事件未收录在该巡查集合中')
    return {'ok':True}


class PatrolRemovalInput(BaseModel):
    event_ids: list[int] = Field(min_length=1,max_length=500)


@router.post('/patrol/collections/{pid}/events/remove')
def remove_patrol_events(pid: int,data: PatrolRemovalInput):
    return {'removed':patrol_work.remove_events(pid,data.event_ids)}


@router.post('/patrol/plans/{pid}/preview/{kind}', status_code=201)
async def preview_patrol_review(pid: int,kind: Literal['assess','report']):
    review = await patrol_work.prepare_review(pid,kind)
    if not review:
        raise HTTPException(409,'巡查任务不可用或尚无轮次')
    return review


@router.post('/patrol/reviews/{sid}/submit', status_code=202)
async def submit_patrol_review(sid: int):
    from .main import launch

    review = patrol_work.submit_review(sid)
    if not review:
        raise HTTPException(409,'当前批次不可提交，或已有同类操作在执行，请刷新后重新预览')
    launch(patrol_work.execute_review(review))
    return {'id':sid,'status':'queued'}


@router.get('/patrol/runs/{rid}')
def patrol_run_details(rid: int):
    job = patrol_work.details(rid)
    if not job:
        raise HTTPException(404,'巡查任务不存在')
    return job


@router.post('/patrol/runs/{rid}/{action}')
async def change_patrol_run(rid: int,action: Literal['pause','resume','assess','report']):
    job = patrol_work.action(rid,action)
    if not job:
        raise HTTPException(404,'巡查任务不存在')
    if job.get('unchanged'):
        raise HTTPException(409,'任务状态已变化，请刷新后重试')
    return job


@router.get('/focus')
def focus():
    return {'events': focus_events(), 'method': '站点覆盖、近6小时新增、当前榜单位置、人工关注和待核验线索的可解释规则评分；不逐条调用模型'}


@router.get('/intelligence')
def intel_candidates():
    from .triage import intelligence_leads
    return intelligence_leads()


class FlagInput(BaseModel):
    enabled: bool


@router.patch('/intelligence/{event_id}/flag')
def flag_event(event_id: int, data: FlagInput):
    if not one('SELECT id FROM visible_events WHERE id=?',(event_id,)):
        raise HTTPException(404,'事件不存在')
    with connection() as c:
        c.execute('INSERT INTO intel_flags(event_id,enabled,updated_at) VALUES(?,?,?) ON CONFLICT(event_id) DO UPDATE SET enabled=excluded.enabled,updated_at=excluded.updated_at,seen_document=CASE WHEN intel_flags.enabled=0 THEN 0 ELSE intel_flags.seen_document END,seen_claim=CASE WHEN intel_flags.enabled=0 THEN 0 ELSE intel_flags.seen_claim END',
                  (event_id,int(data.enabled),now()))
    return {'ok':True}


class ReadInput(BaseModel):
    document_id: int = Field(gt=0)
    claim_id: int | None = Field(default=None,ge=0)


@router.post('/intelligence/{event_id}/read')
def acknowledge(event_id: int, data: ReadInput):
    with connection() as c:
        valid=c.execute('SELECT 1 FROM visible_documents WHERE event_id=? AND id=?',(event_id,data.document_id)).fetchone()
        if not valid:
            raise HTTPException(422,'提示材料已变化，请刷新')
        cursor=data.claim_id
        if cursor is None:
            cursor=c.execute('SELECT coalesce(max(h.id),0) FROM claim_history h JOIN claims c ON c.id=h.claim_id WHERE c.event_id=?',(event_id,)).fetchone()[0]
        elif cursor and not c.execute('SELECT 1 FROM claim_history h JOIN claims c ON c.id=h.claim_id WHERE c.event_id=? AND h.id=?',(event_id,cursor)).fetchone():
            raise HTTPException(422,'核验记录已变化，请刷新')
        c.execute('UPDATE intel_flags SET seen_document=max(seen_document,?),seen_claim=max(seen_claim,?) WHERE event_id=? AND enabled=1',(data.document_id,cursor,event_id))
    return {'ok':True}


class ReportInput(BaseModel):
    event_ids: list[int] | None = Field(default=None,min_length=1,max_length=30)
    day: date | None = None


@router.post('/reports/{kind}')
async def report(kind: str, data: ReportInput | None = None):
    if kind not in ('opinion', 'intelligence'):
        raise HTTPException(422, '报告类型无效')
    if kind!='opinion' and data and data.day is not None:
        raise HTTPException(422, '日期选择用于舆情观察报告')
    try:
        return await daily_report(kind, data.event_ids if data else None, day=data.day if data else None)
    except ValueError as exc:
        raise HTTPException(422,str(exc)) from exc


@router.get('/reports')
def reports(kind: str = ''):
    import json
    query = """SELECT r.*,coalesce(t.input_tokens+t.output_tokens,0) tokens FROM daily_reports r LEFT JOIN tasks t ON t.id=r.task_id WHERE (?='' OR r.kind=?) AND NOT EXISTS (
        SELECT 1 FROM json_each(r.content,'$.findings') f,json_each(f.value,'$.evidence_ids') i
        WHERE i.value NOT IN (SELECT id FROM visible_documents))
        AND NOT EXISTS (SELECT 1 FROM json_each(r.content,'$.evidence') d
        WHERE json_extract(d.value,'$.id') NOT IN (SELECT id FROM visible_documents))
        AND NOT EXISTS (SELECT 1 FROM json_each(r.content,'$.event_ids') e
        WHERE e.value NOT IN (SELECT id FROM visible_events)) ORDER BY r.id DESC LIMIT 20"""
    return [{**r, 'content':json.loads(r['content'])} for r in rows(query,(kind,kind))]


class RelationInput(BaseModel):
    source_event_id: int
    target_event_id: int
    relation: str = Field(min_length=2, max_length=40)
    note: str = Field(min_length=8, max_length=1200)
    evidence_ids: list[int] = Field(min_length=2, max_length=20)


@router.post('/graph/relations')
def add_relation(data: RelationInput):
    if data.source_event_id == data.target_event_id:
        raise HTTPException(422, '关系两端不能是同一事件')
    for eid in (data.source_event_id, data.target_event_id):
        if not one('SELECT id FROM visible_events WHERE id=?', (eid,)):
            raise HTTPException(404, '关联事件不存在')
    documents=rows('SELECT id,event_id FROM visible_documents WHERE event_id IN (?,?) AND duplicate_of IS NULL', (data.source_event_id, data.target_event_id))
    valid = {d['id'] for d in documents}
    if not set(data.evidence_ids).issubset(valid):
        raise HTTPException(422, '关系证据必须属于关联的两个事件')
    if {d['event_id'] for d in documents if d['id'] in data.evidence_ids} != {data.source_event_id,data.target_event_id}:
        raise HTTPException(422,'请至少为关系两端各选择一条材料，单侧材料不足以确认事件之间的关系')
    with connection() as c:
        rid = c.execute('INSERT INTO graph_relations(source_event_id,target_event_id,relation,note,evidence_ids,created_at) VALUES(?,?,?,?,?,?)', (data.source_event_id,data.target_event_id,data.relation,data.note,encode(data.evidence_ids),now())).lastrowid
    return {'id': rid}


@router.delete('/graph/relations/{relation_id}')
def disable_relation(relation_id: int):
    with connection() as c:
        c.execute('UPDATE graph_relations SET enabled=0 WHERE id=?', (relation_id,))
    return {'ok': True}


@router.get('/channels')
def channels():
    return messaging.channel_status()


@router.post('/channels/{provider}/login')
async def channel_login(provider: str):
    try:
        return await messaging.start_login(provider)
    except Exception as exc:
        raise HTTPException(400, str(exc) if isinstance(exc, ValueError) else '扫码入口请求失败，请稍后重试')


@router.get('/channels/login/{login_id}')
def login_status(login_id: str):
    state = messaging.pending.get(login_id)
    if not state:
        raise HTTPException(404, '登录会话不存在或已过期')
    return messaging.public_login(state)


class PinInput(BaseModel):
    pin: str = Field(pattern=r'^\d{4,8}$')


@router.post('/channels/login/{login_id}/pin')
def submit_pin(login_id: str, data: PinInput):
    state = messaging.pending.get(login_id)
    if not state or 'need_verifycode' not in state['status']:
        raise HTTPException(400, '当前登录不需要验证码')
    state['pin'] = data.pin
    return {'ok': True}


@router.delete('/channels/login/{login_id}')
async def cancel_login(login_id: str):
    state = messaging.pending.get(login_id)
    if state:
        if state.get('task'):
            state['task'].cancel()
        state.update({'status': 'expired', 'qr': None})
    return {'ok': True}


class ChannelInput(BaseModel):
    enabled: bool


@router.patch('/channels/{channel_id}')
async def update_channel(channel_id: str, data: ChannelInput):
    with connection() as c:
        c.execute('UPDATE channels SET enabled=?,status=? WHERE id=?', (int(data.enabled), 'connected' if data.enabled else 'paused',channel_id))
    if data.enabled:
        messaging.ensure_worker(channel_id)
    elif channel_id in messaging.workers:
        messaging.workers[channel_id].cancel()
    return {'ok': True}


@router.delete('/channels/{channel_id}')
async def revoke_channel(channel_id: str):
    with connection() as c:
        c.execute("UPDATE channels SET enabled=0,status='revoked',credentials=? WHERE id=?", (messaging.seal({'owner': '', 'revoked': True}), channel_id))
        c.execute('UPDATE chat_sessions SET subscribed=0 WHERE channel_id=?', (channel_id,))
    if channel_id in messaging.workers:
        messaging.workers[channel_id].cancel()
    return {'ok': True}


@router.get('/platforms')
def platform_status(q: str = '', offset: int = 0):
    return collectors.platform_status(q[:100], max(0,offset))


@router.patch('/platforms/{platform}/auto')
def auto_profile(platform: str, data: ChannelInput):
    if platform not in ('xhs','wb','dy'):
        raise HTTPException(422, '平台不支持自动专题采样')
    with connection() as c:
        c.execute('UPDATE social_profiles SET auto_enabled=? WHERE platform=?', (int(data.enabled), platform))
    return {'ok': True}


class CrawlInput(BaseModel):
    keywords: str = Field(min_length=2, max_length=100)
    maximum: int = Field(default=15, ge=5, le=30)
    engine: str = Field(default='mediacrawler',pattern='^(web|mediacrawler)$')


@router.post('/platforms/{platform}/crawl')
async def crawl(platform: str, data: CrawlInput):
    try:
        jid = collectors.create_job(platform, data.keywords, data.maximum, data.engine)
        messaging.spawn(collectors.run_crawler(jid, platform, data.keywords, data.maximum))
        return {'job_id': jid}
    except ValueError as exc:
        raise HTTPException(400, str(exc))


@router.post('/platforms/jobs/{job_id}/stop')
async def stop_job(job_id: str):
    collectors.cancelled.add(job_id)
    process = collectors.processes.get(job_id)
    if process and process.returncode is None:
        await collectors.terminate_process(process)
    return {'ok': True}


@router.post('/platforms/jobs/{job_id}/continue')
def continue_job(job_id: str):
    job=one("SELECT id FROM crawler_jobs WHERE id=? AND status='running' AND engine='web'",(job_id,))
    if not job:
        raise HTTPException(400,'当前任务不支持继续；请重新发起网页采样')
    (collectors.config.DB_PATH.parent/'crawler'/job_id/'continue.signal').touch()
    return {'ok':True}


class ArticleInput(BaseModel):
    url: str = Field(max_length=2000)


@router.post('/platforms/wechat/articles')
async def add_article(data: ArticleInput):
    parsed = urlparse(data.url)
    if parsed.scheme != 'https' or parsed.hostname != 'mp.weixin.qq.com' or parsed.username or parsed.port not in (None,443):
        raise HTTPException(422, '请提供微信公众号 https 原文链接')
    with connection() as c:
        c.execute('INSERT OR IGNORE INTO article_targets(url) VALUES(?)', (data.url,))
    target = one('SELECT * FROM article_targets WHERE url=?', (data.url,))
    messaging.spawn(collectors.collect_target(target))
    return {'id': target['id']}


@router.delete('/platforms/wechat/articles/{target_id}')
def disable_article(target_id: int):
    with connection() as c:
        c.execute('UPDATE article_targets SET enabled=0 WHERE id=?', (target_id,))
    return {'ok': True}
