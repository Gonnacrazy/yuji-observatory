"""Read-only task and Token summaries for the workbench."""
from datetime import datetime, timedelta
import json
from typing import Literal

from fastapi import APIRouter, Query

from . import collectors, config
from .db import TZ, connection

router = APIRouter(prefix='/api/workbench')
MODULES = {
    'collect': '公开来源采集', 'agents': '事件研判与跟进', 'patrol': '自主巡查',
    'platforms': '平台专题采样', 'campaigns': '专项行动', 'reports': '舆情与重点情报',
    'messages': '手机会话', 'screen': '动态大屏',
}
TASK_NAMES = {
    'collect':'手动巡查', 'scheduled_collect':'定时采集', 'brief':'事件简报',
    'question':'事件问答', 'followup':'事件跟进', 'verify':'主张核验',
    'daily_intelligence':'重点情报成报', 'situation_brief':'大屏态势简析',
    'patrol_report':'Agent 巡查报告', 'campaign_report':'专项报告',
    'model_probe':'模型接口验证', 'sample':'专题采样', 'article':'公众号文章检查',
    'round':'巡查采集', 'assess':'规则研判', 'report':'Agent 巡查报告',
    'scan':'专项巡查', 'backfill':'专项历史补采', 'opinion':'舆情观察报告',
    'intelligence':'重点情报报告', 'send':'手机推送', 'receive':'手机指令',
}
ACTIVE = ('queued','running','waiting','pausing','stopping','pending','processing')
STORES = """
WITH activity(module,id,kind,subject,state,stamp,finished,error,spent,estimated,model,details,steps) AS (
    SELECT CASE
      WHEN t.kind IN ('collect','scheduled_collect') THEN 'collect'
      WHEN t.kind='daily_intelligence' THEN 'reports'
      WHEN t.kind='situation_brief' THEN 'screen'
      WHEN t.kind='patrol_report' THEN 'patrol'
      ELSE 'agents' END,
      t.id,t.kind,e.title,t.status,t.created_at,t.finished_at,t.error,t.input_tokens+t.output_tokens,
      t.usage_estimated,t.model,
      CASE WHEN t.kind IN ('collect','scheduled_collect') THEN
        json_patch(coalesce(t.result,'{}'),json_object(
          'sources_total',json_extract(t.steps,'$[0].source_total'),
          'sources_done',(SELECT count(*) FROM json_each(t.steps) x WHERE json_extract(x.value,'$.role')='采集器')))
      END,t.steps
    FROM visible_tasks t LEFT JOIN visible_events e ON e.id=t.event_id
    WHERE (t.event_id IS NULL OR e.id IS NOT NULL)
      AND NOT EXISTS(SELECT 1 FROM patrol_reviews r WHERE r.agent_id=t.id)
      AND NOT EXISTS(SELECT 1 FROM campaign_reports r WHERE r.task_id=t.id)
    UNION ALL
    SELECT 'platforms',j.id,'sample',j.keywords,j.status,j.created_at,j.finished_at,j.error,NULL,0,NULL,
      json_object('platform',j.platform,'captured',j.captured,'added',j.imported,'duplicates',j.duplicates,'limit',j.max_items),NULL
    FROM crawler_jobs j WHERE j.deleted_at IS NULL
    UNION ALL
    SELECT 'platforms',a.id,'article','微信公众号',CASE a.status WHEN 'healthy' THEN 'completed' ELSE 'failed' END,
      a.last_checked,a.last_checked,a.error,NULL,0,NULL,NULL,NULL FROM article_targets a WHERE a.last_checked IS NOT NULL
    UNION ALL
    SELECT 'patrol',r.id,'round',p.name,r.status,r.created_at,r.finished_at,r.error,NULL,0,NULL,
      json_object('round',r.round_number,'progress',json(r.progress),
                  'sources_total',coalesce(json_array_length(r.options,'$.source_ids'),0)+coalesce(json_array_length(r.options,'$.platforms'),0)),NULL
    FROM patrol_runs r LEFT JOIN patrol_plans p ON p.id=r.plan_id
    UNION ALL
    SELECT 'patrol',s.id,s.kind,p.name,s.status,coalesce(s.submitted_at,s.created_at),coalesce(s.finished_at,t.finished_at),
      coalesce(s.error,t.error),t.input_tokens+t.output_tokens,t.usage_estimated,t.model,
      json_object('progress',json(s.progress),'round',r.round_number,
                  'events',json_extract(s.counts,'$.events'),'materials',json_extract(s.counts,'$.matched')),t.steps
    FROM patrol_reviews s JOIN patrol_runs r ON r.id=s.run_id LEFT JOIN patrol_plans p ON p.id=r.plan_id
    LEFT JOIN visible_tasks t ON t.id=s.agent_id WHERE s.status<>'preview'
    UNION ALL
    SELECT 'campaigns',r.id,CASE r.kind WHEN 'history' THEN 'backfill' ELSE 'scan' END,p.name,
      r.status,r.created_at,r.finished_at,r.error,NULL,0,NULL,
      json_object('added',r.added,'sources_total',json_array_length(p.sources)),NULL
    FROM campaign_runs r JOIN campaigns p ON p.id=r.campaign_id
    UNION ALL
    SELECT 'campaigns',r.id,'campaign_report',p.name,r.state,r.created_at,t.finished_at,
      coalesce(r.error,t.error),coalesce(t.input_tokens+t.output_tokens,r.tokens),t.usage_estimated,t.model,
      json_object('from',r.day_from,'to',r.day_to),t.steps
    FROM campaign_reports r JOIN campaigns p ON p.id=r.campaign_id LEFT JOIN visible_tasks t ON t.id=r.task_id
    UNION ALL
    SELECT 'reports',d.id,d.kind,d.title,'completed',d.created_at,d.created_at,NULL,NULL,0,NULL,NULL,NULL
    FROM daily_reports d WHERE d.task_id IS NULL
    UNION ALL
    SELECT 'messages',o.id,'send',c.display_name,o.status,o.created_at,NULL,o.error,NULL,0,NULL,
      json_object('command',o.command),NULL
    FROM outbox o JOIN channels c ON c.id=o.channel_id
    UNION ALL
    SELECT 'messages',i.id,'receive',c.display_name,i.status,i.created_at,NULL,i.error,NULL,0,NULL,
      json_object('command',i.command),NULL
    FROM inbox i JOIN channels c ON c.id=i.channel_id
)
"""


@router.get('/usage')
def usage(days: Literal['7','30'] = '7'):
    days = int(days)
    today = datetime.now(TZ).date()
    start = (today-timedelta(days=days-1)).isoformat()
    with connection() as db:
        db.execute('BEGIN')
        recorded = {r['day']:dict(r) for r in db.execute("""
            SELECT substr(created_at,1,10) day,sum(input_tokens) input,sum(output_tokens) output,
                   sum(CASE WHEN usage_estimated THEN input_tokens+output_tokens ELSE 0 END) estimated,
                   sum(CASE WHEN input_tokens+output_tokens>0 THEN 1 ELSE 0 END) tasks
            FROM tasks WHERE created_at>=? GROUP BY day""",(start,))}
        removed = dict(db.execute('SELECT day,tokens FROM removed_usage WHERE day>=?',(start,)))
    series = []
    for offset in range(days-1,-1,-1):
        day = (today-timedelta(days=offset)).isoformat()
        point = recorded.get(day,{'day':day,'input':0,'output':0,'estimated':0,'tasks':0})
        point['removed'] = removed.get(day,0)
        point['total'] = point['input']+point['output']+point['removed']
        series.append(point)
    return {'points':series,'daily_limit':config.DAILY_BUDGET,'timezone':'Asia/Shanghai'}


@router.get('/activity')
def activity(module: str = '', status: Literal['all','active','attention'] = 'all',
             page: int = Query(default=0,ge=0,le=100000)):
    where, args = [], []
    if module:
        where.append('module=?')
        args.append(module)
    if status=='active':
        where.append('state IN ('+','.join('?' for _ in ACTIVE)+')')
        args.extend(ACTIVE)
    elif status=='attention':
        where.append("state IN ('partial','failed','interrupted','error','cancelled','paused')")
    clause = (' WHERE '+' AND '.join(where)) if where else ''
    with connection() as db:
        db.execute('BEGIN')
        total = db.execute(STORES+'SELECT count(*) FROM activity'+clause,args).fetchone()[0]
        page = min(page,max(0,(total-1)//12))
        data = [dict(r) for r in db.execute(STORES+'''
            SELECT * FROM activity'''+clause+'''
            ORDER BY CASE WHEN state IN ('queued','running','waiting','pausing','stopping','pending','processing')
                          THEN 0 ELSE 1 END, stamp DESC,module,kind,id DESC LIMIT 12 OFFSET ?''',(*args,page*12))]
        for row in data:
            if row['module']=='campaigns' and row['kind'] in ('scan','backfill'):
                row['sources'] = [dict(s) for s in db.execute('''
                    SELECT source_id,status,checked,matched,added,note FROM campaign_run_sources
                    WHERE run_id=? ORDER BY source_id''',(row['id'],))]
    for row in data:
        row['details'] = json.loads(row['details'] or '{}') or {}
        row['steps'] = json.loads(row['steps'] or '[]')[-30:]
        if row['kind']=='sample':
            row['details']['platform'] = collectors.PLATFORMS.get(row['details']['platform'],row['details']['platform'])
            if row['state'] in ('running','waiting'):
                log = collectors.read_progress(config.DB_PATH.parent/'crawler'/row['id'])
                row['details']['message'] = log.get('message')
        row['title'] = TASK_NAMES.get(row['kind'],row['kind'])
    return {'items':data,'total':total,'page':page,'size':12,'modules':MODULES}
