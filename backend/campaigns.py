"""Collection and coverage for independently stored investigations."""
import asyncio
import hashlib
import json
import re
import uuid
from datetime import date, datetime, time, timedelta
from typing import Literal

import httpx
from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field, field_validator, model_validator

from . import campaign_sources as sources, config
from .db import TZ, connection, encode, now, one, rows
from .pipeline import canonical_url
from .sources import Item, valid_link

router=APIRouter(prefix='/api/campaigns')
RUN_TIMES={1:('18:30',),2:('09:30','18:30')}
PAGE_BUDGET=3


def init():
    with connection() as db:
        db.executescript("""
        CREATE TABLE IF NOT EXISTS campaigns(
          id TEXT PRIMARY KEY, name TEXT NOT NULL, template TEXT NOT NULL, terms TEXT NOT NULL,
          sources TEXT NOT NULL, steam_app_id INTEGER, start_date TEXT NOT NULL, end_date TEXT,
          frequency INTEGER NOT NULL, history_mode TEXT NOT NULL, history_start TEXT,
          paused INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS campaign_runs(
          id INTEGER PRIMARY KEY, campaign_id TEXT NOT NULL REFERENCES campaigns(id),
          kind TEXT NOT NULL, slot TEXT NOT NULL, day TEXT NOT NULL, status TEXT NOT NULL,
          lower_bound TEXT, upper_bound TEXT NOT NULL, created_at TEXT NOT NULL,
          started_at TEXT, finished_at TEXT, added INTEGER NOT NULL DEFAULT 0,error TEXT,
          UNIQUE(campaign_id,slot)
        );
        CREATE UNIQUE INDEX IF NOT EXISTS campaign_active_run ON campaign_runs(campaign_id)
          WHERE status IN ('queued','running');
        CREATE TABLE IF NOT EXISTS campaign_run_sources(
          run_id INTEGER NOT NULL REFERENCES campaign_runs(id), source_id TEXT NOT NULL, status TEXT NOT NULL,
          checked INTEGER NOT NULL, matched INTEGER NOT NULL, added INTEGER NOT NULL, note TEXT NOT NULL,
          PRIMARY KEY(run_id,source_id)
        );
        CREATE TABLE IF NOT EXISTS campaign_materials(
          id INTEGER PRIMARY KEY, campaign_id TEXT NOT NULL REFERENCES campaigns(id), source_id TEXT NOT NULL,
          source_name TEXT NOT NULL,title TEXT NOT NULL,url TEXT NOT NULL,content TEXT NOT NULL,content_kind TEXT NOT NULL,
          published_at TEXT,observed_at TEXT NOT NULL,day TEXT NOT NULL,time_basis TEXT NOT NULL,phase TEXT NOT NULL,
          rank INTEGER,raw_heat TEXT,digest TEXT NOT NULL,first_run INTEGER NOT NULL REFERENCES campaign_runs(id),
          UNIQUE(campaign_id,source_id,digest)
        );
        CREATE INDEX IF NOT EXISTS campaign_material_days ON campaign_materials(campaign_id,day DESC,id DESC);
        CREATE TABLE IF NOT EXISTS campaign_history(
          campaign_id TEXT NOT NULL REFERENCES campaigns(id),source_id TEXT NOT NULL,cursor TEXT,status TEXT NOT NULL,
          updated_at TEXT NOT NULL,PRIMARY KEY(campaign_id,source_id)
        );
        CREATE TABLE IF NOT EXISTS campaign_source_last_attempt(source_id TEXT PRIMARY KEY,started_at TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS campaign_reports(
          id INTEGER PRIMARY KEY,campaign_id TEXT NOT NULL REFERENCES campaigns(id),
          task_id TEXT REFERENCES tasks(id) ON DELETE SET NULL,mode TEXT NOT NULL,state TEXT NOT NULL,
          cache_key TEXT NOT NULL,created_at TEXT NOT NULL,day_from TEXT,day_to TEXT,focus TEXT NOT NULL,
          max_material_id INTEGER NOT NULL,content TEXT,tokens INTEGER NOT NULL DEFAULT 0,error TEXT
        );
        CREATE INDEX IF NOT EXISTS campaign_report_lookup ON campaign_reports(campaign_id,cache_key,state);
        CREATE UNIQUE INDEX IF NOT EXISTS campaign_active_report ON campaign_reports(campaign_id)
          WHERE state IN ('queued','running');
        """)
        db.execute("UPDATE campaign_runs SET status='interrupted',finished_at=?,error='后端已重启，可按来源检查覆盖' WHERE status='running'",(now(),))
        db.execute("UPDATE campaign_reports SET state='interrupted',tokens=coalesce((SELECT input_tokens+output_tokens FROM tasks WHERE id=campaign_reports.task_id),tokens),error='后端已重启，请手动重试' WHERE state IN ('queued','running')")


class CampaignInput(BaseModel):
    name: str=Field(min_length=2,max_length=80)
    template: Literal['general','game','cve']='general'
    terms: list[str]=Field(default_factory=list,max_length=8)
    sources: list[str]=Field(min_length=1,max_length=12)
    steam_app_id: int | None=Field(default=None,ge=1,le=4294967295)
    start_date: date
    end_date: date | None=None
    frequency: Literal[1,2]=1
    history_mode: Literal['none','date','all']='none'
    history_start: date | None=None

    @field_validator('terms')
    @classmethod
    def clean_terms(cls,values):
        terms=list(dict.fromkeys(v.strip() for v in values if v.strip()))
        if any(not 2<=len(v)<=32 or ',' in v or '，' in v for v in terms):
            raise ValueError('关键词每项 2 至 32 字，请分开填写')
        return terms

    @model_validator(mode='after')
    def dates_and_sources(self):
        self.name=self.name.strip()
        if len(self.name)<2:
            raise ValueError('请输入专项名称')
        if self.template!='cve' and not self.terms and set(self.sources)!={'steam'}:
            raise ValueError('请输入主题关键词')
        if 'steam' in self.sources and not self.steam_app_id:
            raise ValueError('启用 Steam 时需填写 AppID')
        if self.end_date and self.end_date<self.start_date:
            raise ValueError('结束日期应不早于开始日期')
        if self.history_mode=='date' and (not self.history_start or self.history_start>=self.start_date):
            raise ValueError('历史起点应早于专项开始日期')
        return self


class ScheduleInput(BaseModel):
    end_date: date | None=None
    frequency: Literal[1,2]


class RunInput(BaseModel):
    kind: Literal['regular','history']='regular'


def midnight(day):
    return datetime.combine(date.fromisoformat(day),time.min,tzinfo=TZ).isoformat(timespec='seconds')


def decode_campaign(entry):
    return {**entry,'terms':json.loads(entry['terms']),'sources':json.loads(entry['sources'])}


def runtime_state(entry,today):
    if entry['end_date'] and today>entry['end_date']:
        return 'ended'
    if entry['paused']:
        return 'paused'
    return 'upcoming' if today<entry['start_date'] else 'active'


def require_campaign(cid):
    entry=one('SELECT * FROM campaigns WHERE id=?',(cid,))
    if not entry:
        raise HTTPException(404,'专项不存在')
    return decode_campaign(entry)


def get_slot(campaign,clock):
    today=clock.date().isoformat()
    if runtime_state(campaign,today)!='active':
        return None
    allowed=[slot for slot in RUN_TIMES[campaign['frequency']] if slot<=clock.strftime('%H:%M')]
    return today+'T'+allowed[-1] if allowed else None


def enqueue(db,campaign,kind,clock,slot=None):
    cid=campaign['id']
    stamp=clock.isoformat(timespec='seconds')
    day=stamp[:10]
    if db.execute("SELECT 1 FROM campaign_runs WHERE campaign_id=? AND status IN ('queued','running')",(cid,)).fetchone():
        return None
    if kind=='regular':
        if runtime_state(campaign,day)!='active':
            return None
        daily=db.execute("SELECT count(*) n,max(created_at) latest FROM campaign_runs WHERE campaign_id=? AND day=? AND kind='regular'",(cid,day)).fetchone()
        if daily['n']>=campaign['frequency'] or daily['latest'] and (clock-datetime.fromisoformat(daily['latest'])).total_seconds()<3600:
            return None
        prior=db.execute("""SELECT started_at FROM campaign_runs WHERE campaign_id=? AND kind='regular' AND status IN ('completed','partial')
                            ORDER BY id DESC LIMIT 1""",(cid,)).fetchone()
        lower=midnight(campaign['start_date'])
        if prior:
            overlap=datetime.fromisoformat(prior['started_at'])-timedelta(days=2)
            lower=max(lower,overlap.isoformat(timespec='seconds'))
        upper=stamp
        slot=slot or 'manual:'+uuid.uuid4().hex
    else:
        if campaign['history_mode']=='none' or campaign['paused'] or day<campaign['start_date']:
            return None
        prior=db.execute("SELECT created_at FROM campaign_runs WHERE campaign_id=? AND kind='history' ORDER BY id DESC LIMIT 1",(cid,)).fetchone()
        if prior and (clock-datetime.fromisoformat(prior['created_at'])).total_seconds()<1800:
            return None
        lower=midnight(campaign['history_start']) if campaign['history_mode']=='date' else None
        upper=min(midnight(campaign['start_date']),stamp)
        if lower and lower>=upper:
            return None
        slot='history:'+uuid.uuid4().hex
    result=db.execute("""INSERT OR IGNORE INTO campaign_runs(campaign_id,kind,slot,day,status,lower_bound,upper_bound,created_at)
                         VALUES(?,?,?,?,'queued',?,?,?)""",(cid,kind,slot,day,lower,upper,stamp))
    return result.lastrowid if result.rowcount else None


def assign_due(clock):
    with connection() as db:
        db.execute('BEGIN IMMEDIATE')
        for raw in db.execute('SELECT * FROM campaigns WHERE paused=0').fetchall():
            campaign=decode_campaign(dict(raw))
            slot=get_slot(campaign,clock)
            if slot and enqueue(db,campaign,'regular',clock,slot):
                continue
            prior=db.execute("SELECT created_at FROM campaign_runs WHERE campaign_id=? AND kind='history' ORDER BY id DESC LIMIT 1",(campaign['id'],)).fetchone()
            checkpoints=db.execute("SELECT source_id,status FROM campaign_history WHERE campaign_id=?",(campaign['id'],)).fetchall()
            history_states={row['source_id']:row['status'] for row in checkpoints}
            unfinished=any(history_states.get(source) in (None,'more','failed') for source in campaign['sources'])
            if campaign['history_mode']!='none' and unfinished and (not prior or (clock-datetime.fromisoformat(prior[0])).total_seconds()>=21600):
                enqueue(db,campaign,'history',clock)


def read_run():
    with connection() as db:
        db.execute('BEGIN IMMEDIATE')
        today=now()[:10]
        db.execute("""UPDATE campaign_runs SET status='interrupted',finished_at=?,error='计划日期已过，本日留档为缺口'
             WHERE status='queued' AND kind='regular' AND (day<? OR EXISTS(
               SELECT 1 FROM campaigns c WHERE c.id=campaign_runs.campaign_id AND c.end_date IS NOT NULL AND day>c.end_date))""",(now(),today))
        queued=db.execute("""SELECT r.* FROM campaign_runs r JOIN campaigns c ON r.campaign_id=c.id
                             WHERE r.status='queued' AND c.paused=0 ORDER BY r.id LIMIT 1""").fetchone()
        if not queued:
            return None
        started=now()
        db.execute("UPDATE campaign_runs SET status='running',started_at=? WHERE id=?",(started,queued['id']))
        return {**dict(queued),'started_at':started}


def normalized_stamp(raw):
    if not raw:
        return None
    try:
        value=datetime.fromisoformat(raw)
        return (value if value.tzinfo else value.replace(tzinfo=TZ)).astimezone(TZ).isoformat(timespec='seconds')
    except ValueError:
        return None


def store_items(campaign,run,source_id,items):
    source_name=next((s['name'] for s in sources.source_options() if s['id']==source_id),source_id)
    matched=added=0
    with connection() as db:
        db.execute('BEGIN IMMEDIATE')
        for item,observed in items:
            title=item.title.strip()[:300]
            if len(title)<4 or not valid_link(item.url) or not sources.relevant(campaign,source_id,item):
                continue
            observed=normalized_stamp(observed) or run['started_at']
            stated=normalized_stamp(item.published_at)
            actual=stated or observed
            if actual>=run['upper_bound'] and (stated or run['kind']=='history'):
                continue
            if run['lower_bound'] and actual<run['lower_bound']:
                continue
            url=canonical_url(item.url)
            fingerprint=hashlib.sha256((url+'|'+item.title.strip()).encode()).hexdigest()
            if db.execute('SELECT 1 FROM suppressed_material WHERE fingerprint=?',(fingerprint,)).fetchone():
                continue
            text=(item.content or '')[:12000]
            compact=re.sub(r'\s+',' ',text).strip()
            digest=hashlib.sha256((url+'|'+title+'|'+compact).encode()).hexdigest()
            explicit={'kev':'KEV 纳入日','nvd':'NVD 发布日' if run['kind']=='history' else 'NVD 更新日'}
            basis=(explicit.get(source_id) or '原文发布时间') if stated else '观测时间'
            result=db.execute("""INSERT OR IGNORE INTO campaign_materials
                (campaign_id,source_id,source_name,title,url,content,content_kind,published_at,observed_at,day,time_basis,
                 phase,rank,raw_heat,digest,first_run) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (campaign['id'],source_id,source_name,title,url,text,item.content_kind,stated,observed,actual[:10],
                 basis,sources.material_kind(campaign['template'],source_id,item),item.rank,item.raw_heat,digest,run['id']))
            matched+=1
            added+=result.rowcount
    return matched,added


def local_archive(campaign,run,source):
    lower=run['lower_bound'] or ''
    cursor=0
    checked=matched=added=0
    table='documents' if run['kind']=='history' else 'visible_documents'
    while True:
        data=rows(f"""SELECT d.* FROM {table} d JOIN events e ON e.id=d.event_id
                      WHERE d.deleted_at IS NULL AND e.deleted_at IS NULL AND d.duplicate_of IS NULL AND d.id>?
                      AND coalesce(d.published_at,d.collected_at)>=? AND coalesce(d.published_at,d.collected_at)<?
                      AND (d.source_id=? OR EXISTS (
                        SELECT 1 FROM document_sources s WHERE s.document_id=d.id AND s.source_id=?))
                      ORDER BY d.id LIMIT 300""",(cursor,lower,run['upper_bound'],source,source))
        if not data:
            break
        batch=[(Item(d['title'],d['url'],d['content'],d['content_kind'],d['published_at'],
                     d['rank'] if d['source_id']==source else None,d['raw_heat'] if d['source_id']==source else None),d['collected_at']) for d in data]
        m,a=store_items(campaign,run,source,batch)
        checked+=len(data);matched+=m;added+=a;cursor=data[-1]['id']
    return checked,matched,added


def allow_request(source):
    if source not in sources.SOCIAL and source!='nvd':
        return True
    minimum=5400 if source in sources.SOCIAL else 30
    clock=datetime.now(TZ)
    with connection() as db:
        db.execute('BEGIN IMMEDIATE')
        last=db.execute('SELECT started_at FROM campaign_source_last_attempt WHERE source_id=?',(source,)).fetchone()
        if last and (clock-datetime.fromisoformat(last[0])).total_seconds()<minimum:
            return False
        db.execute("""INSERT INTO campaign_source_last_attempt VALUES(?,?)
                      ON CONFLICT(source_id) DO UPDATE SET started_at=excluded.started_at""",(source,clock.isoformat(timespec='seconds')))
    return True


def checkpoint(campaign,source,cursor,status):
    with connection() as db:
        db.execute("""INSERT INTO campaign_history VALUES(?,?,?,?,?)
                      ON CONFLICT(campaign_id,source_id) DO UPDATE SET cursor=excluded.cursor,
                         status=excluded.status,updated_at=excluded.updated_at""",
                   (campaign['id'],source,cursor,status,now()))


async def collect_source(campaign,run,source):
    checked,matched,added=await asyncio.to_thread(local_archive,campaign,run,source)
    note=f'本库检查 {checked} 条，匹配 {matched} 条。'
    historical=run['kind']=='history'
    prior=one('SELECT * FROM campaign_history WHERE campaign_id=? AND source_id=?',(campaign['id'],source)) if historical else None
    cursor=prior['cursor'] if prior else None
    if historical and prior and prior['status'] in ('completed','local_only','limited'):
        return prior['status'],checked,matched,added,note+'该来源已完成既定回查范围。'
    if not config.COLLECTOR_ENABLED:
        return 'local_only',checked,matched,added,note+'全局联网采集已暂停。'
    if (not historical or source=='nvd') and not allow_request(source):
        return 'deferred',checked,matched,added,note+'来源处于冷却期。'
    try:
        for page in range(PAGE_BUDGET if historical or source=='nvd' else 1):
            state=one('SELECT paused FROM campaigns WHERE id=?',(campaign['id'],))
            if state['paused']:
                return 'deferred',checked,matched,added,note+'专项已暂停。'
            capture=await sources.fetch(campaign,source,run['lower_bound'],run['upper_bound'],historical,cursor)
            m,a=await asyncio.to_thread(store_items,campaign,run,source,[(item,run['started_at']) for item in capture.items])
            checked+=len(capture.items);matched+=m;added+=a
            note+=' '+capture.note
            cursor=capture.cursor
            if historical:
                checkpoint(campaign,source,cursor,'more' if capture.more or capture.status=='partial' else capture.status)
            if not capture.more:
                return capture.status,checked,matched,added,note
            if page+1<PAGE_BUDGET:
                await asyncio.sleep(6 if source=='nvd' else 1)
        return 'partial',checked,matched,added,note+'本轮达到分页限额。'+('后续批次从此处继续。' if historical else '范围仍可能有后续页。')
    except (httpx.HTTPError,ValueError,KeyError,OSError) as exc:
        if historical:
            checkpoint(campaign,source,cursor,'failed')
        reason=(str(exc)[:180] if isinstance(exc,ValueError) else
                f'HTTP {exc.response.status_code}' if isinstance(exc,httpx.HTTPStatusError) else type(exc).__name__)
        return 'failed',checked,matched,added,note+'来源异常 '+reason


async def execute_run(run):
    campaign=require_campaign(run['campaign_id'])
    statuses=[]
    for source in campaign['sources']:
        if one('SELECT paused FROM campaigns WHERE id=?',(campaign['id'],))['paused']:
            break
        status,checked,matched,added,message=await collect_source(campaign,run,source)
        with connection() as db:
            db.execute('INSERT OR REPLACE INTO campaign_run_sources VALUES(?,?,?,?,?,?,?)',
                       (run['id'],source,status,checked,matched,added,message))
        statuses.append(status)
    with connection() as db:
        total=db.execute('SELECT count(*) FROM campaign_materials WHERE first_run=?',(run['id'],)).fetchone()[0]
        if len(statuses)==len(campaign['sources']) and all(s=='completed' for s in statuses):
            status='completed'
        elif any(s in ('completed','partial','limited','local_only') for s in statuses) or total:
            status='partial'
        else:
            status='failed' if statuses else 'interrupted'
        db.execute('UPDATE campaign_runs SET status=?,finished_at=?,added=? WHERE id=?',(status,now(),total,run['id']))


async def worker():
    while True:
        run=None
        try:
            if config.COLLECTOR_ENABLED:
                assign_due(datetime.now(TZ))
            run=read_run()
            if run:
                await execute_run(run)
        except asyncio.CancelledError:
            if run:
                with connection() as db:
                    db.execute("UPDATE campaign_runs SET status='interrupted',finished_at=?,error='服务停止' WHERE id=?",(now(),run['id']))
            raise
        except Exception as exc:
            if run:
                with connection() as db:
                    db.execute("UPDATE campaign_runs SET status='failed',finished_at=?,error=? WHERE id=?",
                               (now(),type(exc).__name__,run['id']))
            import logging
            logging.getLogger('yuji').warning('专项巡查中断 %s',type(exc).__name__)
        await asyncio.sleep(4 if run else 12)


def campaign_summary(entry):
    return {**entry,'state':runtime_state(entry,now()[:10]),'times':RUN_TIMES[entry['frequency']]}


@router.get('/options')
def options():
    from .agents import budget
    return {'templates':sources.TEMPLATES,'sources':sources.source_options(),'today':now()[:10],
            'times':RUN_TIMES,'collector_enabled':config.COLLECTOR_ENABLED,'model_ready':budget()['configured']}


@router.get('')
def list_campaigns():
    result=rows("""SELECT c.*, (SELECT count(*) FROM campaign_materials m WHERE m.campaign_id=c.id) materials,
                   (SELECT max(coalesce(finished_at,created_at)) FROM campaign_runs r WHERE r.campaign_id=c.id) last_run
                   FROM campaigns c ORDER BY c.created_at DESC,c.id DESC""")
    return [campaign_summary(decode_campaign(row)) for row in result]


@router.post('')
def create_campaign(spec: CampaignInput):
    if not set(spec.sources).issubset({item['id'] for item in sources.source_options()}):
        raise HTTPException(422,'请选择已接入的来源')
    cid=uuid.uuid4().hex[:16]
    with connection() as db:
        db.execute("""INSERT INTO campaigns(id,name,template,terms,sources,steam_app_id,start_date,end_date,
                      frequency,history_mode,history_start,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
                   (cid,spec.name,spec.template,encode(spec.terms),encode(list(dict.fromkeys(spec.sources))),
                    spec.steam_app_id,spec.start_date.isoformat(),spec.end_date.isoformat() if spec.end_date else None,
                    spec.frequency,spec.history_mode,spec.history_start.isoformat() if spec.history_start and spec.history_mode=='date' else None,now()))
        campaign=decode_campaign(dict(db.execute('SELECT * FROM campaigns WHERE id=?',(cid,)).fetchone()))
        if spec.history_mode!='none':
            enqueue(db,campaign,'history',datetime.now(TZ))
    return campaign_summary(campaign)


@router.patch('/{cid}/schedule')
def update_schedule(cid: str,spec: ScheduleInput):
    campaign=require_campaign(cid)
    if spec.end_date and spec.end_date.isoformat()<campaign['start_date']:
        raise HTTPException(422,'结束日期应不早于开始日期')
    with connection() as db:
        db.execute('UPDATE campaigns SET end_date=?,frequency=? WHERE id=?',
                   (spec.end_date.isoformat() if spec.end_date else None,spec.frequency,cid))
    return campaign_summary(require_campaign(cid))


@router.post('/{cid}/state/{state}')
def update_state(cid: str,state: Literal['pause','resume']):
    require_campaign(cid)
    with connection() as db:
        db.execute('UPDATE campaigns SET paused=? WHERE id=?',(int(state=='pause'),cid))
    return campaign_summary(require_campaign(cid))


@router.post('/{cid}/runs')
def start_run(cid: str,spec: RunInput):
    with connection() as db:
        db.execute('BEGIN IMMEDIATE')
        raw=db.execute('SELECT * FROM campaigns WHERE id=?',(cid,)).fetchone()
        if not raw:
            raise HTTPException(404,'专项不存在')
        rid=enqueue(db,decode_campaign(dict(raw)),spec.kind,datetime.now(TZ))
        if not rid:
            raise HTTPException(409,'当前不能排队，请检查行动状态、回查范围和当日已排批次')
    return {'id':rid,'status':'queued'}


@router.get('/{cid}')
def campaign_detail(cid: str):
    campaign=campaign_summary(require_campaign(cid))
    runs=rows('SELECT * FROM campaign_runs WHERE campaign_id=? ORDER BY id DESC LIMIT 30',(cid,))
    run_sources=rows('''SELECT s.* FROM campaign_run_sources s WHERE s.run_id IN
        (SELECT id FROM campaign_runs WHERE campaign_id=? ORDER BY id DESC LIMIT 30) ORDER BY s.source_id''',(cid,))
    for run in runs:
        run['sources']=[source for source in run_sources if source['run_id']==run['id']]
    days=rows("""SELECT day,count(*) total,count(DISTINCT source_id) source_count
                 FROM campaign_materials WHERE campaign_id=? GROUP BY day ORDER BY day DESC LIMIT 400""",(cid,))
    run_days=rows("""SELECT day,count(*) runs,sum(status='completed') completed,sum(added) added
                      FROM campaign_runs WHERE campaign_id=? AND kind='regular' GROUP BY day ORDER BY day DESC LIMIT 30""",(cid,))
    coverage={d['day']:d for d in run_days}
    clock=datetime.now(TZ)
    for offset in range(14):
        day=(clock.date()-timedelta(days=offset)).isoformat()
        if day>=campaign['start_date'] and (not campaign['end_date'] or day<=campaign['end_date']):
            elapsed=sum(day<clock.date().isoformat() or slot<=clock.strftime('%H:%M') for slot in campaign['times'])
            record=coverage.setdefault(day,{'day':day,'runs':0,'completed':0,'added':0})
            record['expected']=elapsed
    reports=rows('''SELECT r.id,r.mode,r.state,r.created_at,r.day_from,r.day_to,r.tokens,r.error,r.content,
                           json_extract(t.steps,'$[#-1].message') step
                    FROM campaign_reports r LEFT JOIN visible_tasks t ON t.id=r.task_id
                    WHERE r.campaign_id=? ORDER BY r.id DESC LIMIT 15''',(cid,))
    for r in reports:
        r['content']=json.loads(r['content']) if r['content'] else None
    breakdown=rows('SELECT phase,count(*) n FROM campaign_materials WHERE campaign_id=? GROUP BY phase ORDER BY n DESC',(cid,))
    total=one('SELECT count(*) n FROM campaign_materials WHERE campaign_id=?',(cid,))['n']
    return {**campaign,'days':days,'runs':runs,'coverage':sorted(coverage.values(),key=lambda x:x['day'],reverse=True),
            'history':rows("SELECT source_id,status,updated_at FROM campaign_history WHERE campaign_id=?",(cid,)),
            'reports':reports,'collector_enabled':config.COLLECTOR_ENABLED,'breakdown':breakdown,'total':total}


@router.get('/{cid}/materials')
def materials(cid: str,day: date | None=None,q:str=Query('',max_length=120),offset:int=Query(0,ge=0)):
    require_campaign(cid)
    where=['campaign_id=?']
    args=[cid]
    if day:
        where.append('day=?')
        args.append(day.isoformat())
    if q.strip():
        where.append("instr(lower(title||' '||content),lower(?))")
        args.append(q.strip())
    sql=' FROM campaign_materials WHERE '+' AND '.join(where)
    with connection() as db:
        total=db.execute('SELECT count(*)'+sql,args).fetchone()[0]
        result=db.execute("""SELECT id,source_id,source_name,title,url,substr(content,1,420) excerpt,published_at,
                    observed_at,day,time_basis,phase,rank,raw_heat"""+sql+' ORDER BY day DESC,id DESC LIMIT 24 OFFSET ?',(*args,offset))
        return {'total':total,'materials':[dict(r) for r in result]}
