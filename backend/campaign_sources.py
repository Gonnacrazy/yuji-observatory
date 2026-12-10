"""Low-frequency collection adapters and reusable campaign templates."""
import asyncio
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import re
from time import monotonic

import httpx

from . import collectors, config
from .db import TZ, one, rows
from .sources import Item, clean, fetch_source, parse_rss, valid_link

KEV = 'https://www.cisa.gov/known-exploited-vulnerabilities-catalog'
KEV_DATA = 'https://www.cisa.gov/sites/default/files/feeds/known_exploited_vulnerabilities.json'
KEV_MIRROR = 'https://raw.githubusercontent.com/cisagov/kev-data/develop/known_exploited_vulnerabilities.json'
NVD = 'https://services.nvd.nist.gov/rest/json/cves/2.0'
STEAM = 'https://api.steampowered.com/ISteamNews/GetNewsForApp/v2/'
STEAM_FEED = 'https://store.steampowered.com/feeds/news/app/{app_id}/'
SOCIAL = {'social-xhs':'小红书专题','social-wb':'微博专题','social-dy':'抖音专题'}
ADAPTERS = {
    'kev':('CISA KEV','已知在野利用清单，按纳入日期'),
    'nvd':('NVD 高危 CVE','CVSS ≥ 7.0 的已评分记录'),
    'steam':('Steam 官方公告','按 AppID 读取发布公告'),
    'manual':('人工补录库','查找已入库的本地材料'),
    'social-wechat':('微信公众号','已登记的指定原文与本地历史样本'),
}
TEMPLATES = {
    'general':{'label':'公共事件跟进','sources':['chinanews','xinhua','baidu','social-xhs','social-wb'],
               'description':'持续记录原始回应、进展、争议和处置。'},
    'game':{'label':'游戏版本观察','sources':['steam','ithome','social-xhs','social-wb','social-dy'],
            'description':'跟踪版本公告、上线、维护、热修和玩家反馈。'},
    'cve':{'label':'高价值 CVE 观察','sources':['kev','nvd','securelist','ithome'],
           'description':'聚焦已知在野利用、已评分高危项目与公开修复动态。'},
}
CVE_ID = re.compile(r'\bCVE-\d{4}-\d{4,}\b',re.I)
GAME_TAGS = [
    ('修复与热修',('hotfix','修复','热修','fixes')),
    ('维护与停服',('maintenance','维护','停服')),
    ('版本更新',('patch','update','版本','更新','赛季','season')),
    ('玩家反馈',('反馈','掉帧','卡顿','崩溃','玩家','crash','feedback')),
]
_cache = {}


@dataclass
class Capture:
    items: list[Item]
    note: str
    more: bool = False
    cursor: str | None = None
    status: str = 'completed'


def source_options():
    entries = rows("SELECT id,name,category description FROM sources WHERE kind NOT IN ('external','manual') ORDER BY category,id")
    entries.extend({'id':k,'name':name,'description':description} for k,(name,description) in ADAPTERS.items())
    entries.extend({'id':k,'name':name,'description':'使用已验证的采样会话进行限量搜索'} for k,name in SOCIAL.items())
    return entries


def material_kind(template, source, item):
    text = (item.title+' '+item.content[:300]).casefold()
    if template == 'cve':
        if source == 'kev':
            return '已知在野利用'
        if source == 'nvd':
            return '高危漏洞条目'
        return '修复与威胁动态'
    if template == 'game':
        for label, triggers in GAME_TAGS:
            if any(term in text for term in triggers):
                return label
        return '官方公告' if source=='steam' else '社区与媒体线索'
    from .research import update_type
    return update_type(item.title)


def relevant(campaign, source, item):
    text = (item.title+' '+item.content[:7000]).casefold()
    terms = campaign['terms']
    if source=='steam':
        return True
    if campaign['template']=='cve' and source not in ('kev','nvd') and not CVE_ID.search(text):
        return False
    return not terms or any(word.casefold() in text for word in terms)


def timestamp(text):
    try:
        dt = datetime.fromisoformat(text)
        return (dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)).astimezone(TZ).isoformat(timespec='seconds')
    except (ValueError,TypeError):
        return None


async def get_json(client, url, params=None):
    async with client.stream('GET',url,params=params) as response:
        response.raise_for_status()
        payload=bytearray()
        async for data in response.aiter_bytes():
            payload.extend(data)
            if len(payload)>10_000_000:
                raise ValueError('公开数据响应超过大小上限')
        import json
        return json.loads(payload)


async def kev_archive(client):
    try:
        raw=await get_json(client,KEV_DATA)
    except httpx.HTTPError:
        raw=await get_json(client,KEV_MIRROR)
    entries=raw.get('vulnerabilities')
    if not isinstance(entries,list):
        raise ValueError('KEV 清单结构无法识别')
    items=[]
    for entry in entries:
        cve=entry.get('cveID','')
        stamp=entry.get('dateAdded','')
        if not CVE_ID.fullmatch(cve) or len(stamp)!=10:
            continue
        title=f"{cve} · {entry.get('vendorProject','')} {entry.get('product','')}"
        detail='。'.join(str(x) for x in [
            entry.get('vulnerabilityName',''),entry.get('shortDescription',''),
            '处置指引 '+entry.get('requiredAction',''), 'CISA 要求日期 '+entry.get('dueDate',''),
            '已知勒索利用 '+entry.get('knownRansomwareCampaignUse','未知')])
        items.append(Item(title,KEV+'?search='+cve,detail,'structured',stamp+'T00:00:00+08:00'))
    return Capture(items,'已读取 CISA 提供的整份清单，按清单纳入日期归档。')


def max_cvss(metrics):
    scores=[]
    for key in ('cvssMetricV40','cvssMetricV31','cvssMetricV30','cvssMetricV2'):
        for measure in metrics.get(key,[]):
            score=measure.get('cvssData',{}).get('baseScore')
            if isinstance(score,(int,float)):
                scores.append(score)
    return max(scores,default=0)


async def nvd_range(client, lower, upper, historical, cursor=None):
    # A cursor bounds one worker pass and makes long archives resumable.
    boundary=datetime.fromisoformat(lower) if lower else datetime(2002,1,1,tzinfo=TZ)
    high=datetime.fromisoformat(upper)
    anchor,start_index=None,0
    if cursor:
        current,index=cursor.split('|')
        anchor,start_index=datetime.fromisoformat(current),int(index)
    chunk_end=(anchor or high) if historical else high
    point=max(boundary,chunk_end-timedelta(days=30)) if historical else (anchor or max(boundary,high-timedelta(days=2)))
    if point>=chunk_end:
        return Capture([],'当前日期区间内无新增检索范围。')
    field='pub' if historical else 'lastMod'
    params={field+'StartDate':point.astimezone(timezone.utc).isoformat(),
            field+'EndDate':(chunk_end-timedelta(milliseconds=1)).astimezone(timezone.utc).isoformat(),
            'resultsPerPage':200,'startIndex':start_index,'noRejected':''}
    raw=await get_json(client,NVD,params)
    entries=raw.get('vulnerabilities')
    if not isinstance(entries,list):
        raise ValueError('NVD 响应结构无法识别')
    items=[]
    for wrapper in entries:
        cve=wrapper.get('cve',{})
        cve_id=cve.get('id','')
        score=max_cvss(cve.get('metrics',{}))
        if not CVE_ID.fullmatch(cve_id) or score<7 or cve.get('vulnStatus')=='Rejected':
            continue
        desc=next((d['value'] for d in cve.get('descriptions',[]) if d.get('lang')=='en'),'')
        published=timestamp(cve.get('published'))
        modified=timestamp(cve.get('lastModified'))
        desc=f'CVSS 最高基础评分 {score:g}。首次发布 {published or "未知"}。{desc}'
        items.append(Item(f'{cve_id} · NVD 高危记录',f'https://nvd.nist.gov/vuln/detail/{cve_id}',
                          desc,'structured',published if historical else modified or published))
    total=int(raw.get('totalResults',0))
    next_index=start_index+len(entries)
    if entries and next_index<total:
        page_anchor=chunk_end if historical else point
        next_cursor=f'{page_anchor.isoformat()}|{next_index}'
    else:
        next_cursor=f'{point.isoformat()}|0' if historical and point>boundary else None
    note=f'NVD 查询 {point.date()} 至 {chunk_end.date()}，本页 {len(entries)} / {total} 条，已筛选 CVSS ≥ 7；'+('按首次发布日期。' if historical else '按 NVD 最近修改日期。')
    return Capture(items,note,bool(next_cursor),next_cursor)


async def steam_recent(client, app_id):
    feed=STEAM_FEED.format(app_id=app_id)
    response=await client.get(feed)
    response.raise_for_status()
    if len(response.content)>1_000_000:
        raise ValueError('Steam 公告订阅超过大小上限')
    archive_prefix=f'https://store.steampowered.com/news/app/{app_id}/view/'
    items=[item for item in parse_rss(response.content,feed) if item.url.startswith(archive_prefix)]
    if not items:
        raise ValueError('Steam 公告订阅暂无可识别的官方条目')
    return Capture(items,f'Steam AppID {app_id} 官方公告订阅，当前返回 {len(items)} 条。')


async def steam_archive(client, app_id, lower, upper, historical, cursor=None):
    params={'appid':app_id,'count':50 if historical else 25,'maxlength':1400,'feeds':'steam_community_announcements'}
    if historical:
        bound=datetime.fromisoformat(upper)
        params['enddate']=int(cursor) if cursor else int(bound.timestamp())
    raw=await get_json(client,STEAM,params)
    entries=(raw.get('appnews') or {}).get('newsitems')
    if not isinstance(entries,list):
        raise ValueError('Steam 未返回可识别的 AppID 公告列表')
    items=[]
    stamps=[]
    for entry in entries:
        seconds=int(entry.get('date') or 0)
        if not seconds:
            continue
        stamps.append(seconds)
        link=entry.get('url','')
        if entry.get('feedname')!='steam_community_announcements' or not valid_link(link):
            continue
        stamp=datetime.fromtimestamp(seconds,TZ).isoformat(timespec='seconds')
        items.append(Item(clean(entry.get('title','')),link,clean(entry.get('contents','')),'excerpt',stamp))
    next_cursor=None
    first=int(datetime.fromisoformat(lower).timestamp()) if lower else 0
    if historical and len(entries)==params['count'] and stamps and min(stamps)>first:
        tail=min(stamps)
        if tail>=params['enddate']:
            raise ValueError('Steam 历史分页没有继续向前推进')
        next_cursor=str(tail)
    return Capture(items,f'Steam AppID {app_id} 公告，本页 {len(entries)} 条。',bool(next_cursor),next_cursor)


async def fetch_steam(client, app_id, lower, upper, historical, cursor):
    if not historical:
        try:
            return await steam_recent(client,app_id)
        except (httpx.HTTPError,ValueError):
            return await steam_archive(client,app_id,lower,upper,False)
    try:
        return await steam_archive(client,app_id,lower,upper,True,cursor)
    except (httpx.HTTPError,ValueError):
        result=await steam_recent(client,app_id)
        return Capture(result.items,result.note+' 历史接口访问异常，稍后从原游标续查。',False,cursor,'partial')


async def fetch(campaign, source, lower, upper, historical, cursor=None):
    if source in SOCIAL:
        platform=source.removeprefix('social-')
        if historical:
            return Capture([],'平台搜索提供有限近期结果。历史批次读取本地已留存样本。',status='local_only')
        engine=one("SELECT engine FROM crawler_jobs WHERE platform=? AND deleted_at IS NULL AND status IN ('completed','partial') AND captured>0 ORDER BY created_at DESC LIMIT 1",(platform,))
        if not engine:
            return Capture([],'缺少已验证的采样会话，请先在平台专题采样完成一次采集。',status='unavailable')
        if collectors.runner_lock.locked() or one("SELECT id FROM crawler_jobs WHERE status IN ('waiting','running')"):
            return Capture([],'平台采样正在运行，等待后续轮次。',status='deferred')
        if not campaign['terms']:
            return Capture([],'平台搜索需要主题关键词。',status='unavailable')
        terms=','.join(campaign['terms'][:3])[:100]
        items, partial=await collectors.campaign_browser_sample(platform,terms,10,engine['engine'])
        return Capture(items,'平台公开搜索最多取 10 条，受登录状态和排序窗口限制。',status='partial' if partial else 'completed')
    if source=='manual':
        return Capture([],'读取本地人工补录材料。',status='local_only')
    key=(str(config.DB_PATH),source,campaign.get('steam_app_id') if source=='steam' else None)
    recent=_cache.get(key)
    if recent and not cursor and (source=='kev' or not historical and source not in ('nvd','social-wechat')):
        checked, value=recent
        if monotonic()-checked<600:
            return value
    if source in ('kev','steam','nvd'):
        async with httpx.AsyncClient(timeout=22,trust_env=False,proxy=config.PROXY,follow_redirects=True,
                                    headers={'User-Agent':'YujiCourseProject/0.7 (public source monitoring)'}) as client:
            if source=='kev':
                result=await kev_archive(client)
            elif source=='steam':
                result=await fetch_steam(client,campaign['steam_app_id'],lower,upper,historical,cursor)
            else:
                result=await nvd_range(client,lower,upper,historical,cursor)
    elif source=='social-wechat':
        targets=rows('SELECT url FROM article_targets WHERE enabled=1 ORDER BY id LIMIT 10')
        items=[]
        failures=0
        for target in targets:
            try:
                items.append(await collectors.fetch_wechat_article(target['url']))
            except (ValueError,httpx.HTTPError):
                failures+=1
            await asyncio.sleep(.4)
        status='partial' if failures and items else 'unavailable' if not items else 'completed'
        result=Capture(items,f'检查 {len(targets)} 个已登记原文链接，{failures} 个访问异常。',status=status)
    else:
        registered=one("SELECT * FROM sources WHERE id=? AND kind NOT IN ('external','manual')",(source,))
        if not registered:
            return Capture([],'来源已退出注册表。',status='unavailable')
        result=Capture(await fetch_source(registered),'仅覆盖来源当前公开列表可访问内容。',status='limited' if historical else 'completed')
    if source=='kev' or not historical and source not in ('nvd','social-wechat'):
        if len(_cache)>=64:
            _cache.pop(next(iter(_cache)))
        _cache[key]=(monotonic(),result)
    return result
