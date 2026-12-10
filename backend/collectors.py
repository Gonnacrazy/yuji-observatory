import asyncio
import base64
import json
import os
import re
from tempfile import TemporaryDirectory
import uuid
from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse

import httpx
from bs4 import BeautifulSoup

from . import config
from .db import TZ, connection, encode, now, one, rows
from .sources import Item, clean, decode

PLATFORMS = {'xhs': '小红书', 'wb': '微博', 'dy': '抖音', 'wechat': '微信公众号', '36kr': '36氪'}
runner_lock = asyncio.Lock()
processes = {}
cancelled = set()


async def terminate_process(proc):
    if proc.returncode is not None:
        return
    if os.name == 'nt':
        killer = await asyncio.create_subprocess_exec('taskkill.exe','/PID',str(proc.pid),'/T','/F',stdout=asyncio.subprocess.DEVNULL,stderr=asyncio.subprocess.DEVNULL)
        await killer.wait()
    else:
        proc.terminate()
    await proc.wait()


def crawler_python():
    folder = config.ROOT / 'integrations' / 'runtime' / 'mediacrawler-env'
    return folder / ('Scripts/python.exe' if os.name == 'nt' else 'bin/python')


def register_platforms():
    with connection() as c:
        for platform, name in PLATFORMS.items():
            c.execute('INSERT OR IGNORE INTO sources(id,name,category,kind,url,enabled,status) VALUES(?,?,?,?,?,0,?)',
                      ('social-'+platform, name+'·专题采样', '社交专题', 'external', '', 'needs_login' if platform in ('xhs','wb','dy') else 'needs_target'))
            if platform in ('xhs','wb','dy'):
                c.execute('INSERT OR IGNORE INTO social_profiles(platform) VALUES(?)', (platform,))


def normalize_record(platform, record):
    content = clean(str(record.get('desc') or record.get('content') or record.get('title') or ''))
    title = clean(str(record.get('title') or content[:100]))
    url = record.get('note_url') or record.get('aweme_url') or record.get('url', '')
    allowed = {'xhs': ('xiaohongshu.com',), 'wb': ('weibo.cn','weibo.com'), 'dy': ('douyin.com',)}
    host = urlparse(url).hostname or ''
    if len(title) < 4 or not any(host == x or host.endswith('.'+x) for x in allowed[platform]):
        return None
    raw = record.get('time') or record.get('create_time')
    published = None
    if raw:
        try:
            number = float(raw)
            published = datetime.fromtimestamp(number/1000 if number > 1e11 else number, TZ).isoformat()
        except (ValueError, OSError, OverflowError):
            pass
    kind = record.get('_content_kind', 'platform_text')
    if kind not in ('headline','excerpt','platform_text'):
        kind = 'excerpt'
    metrics = []
    for label, fields in [('赞', ('liked_count','digg_count','attitudes_count')), ('评论', ('comment_count','comments_count')), ('转发', ('share_count','shared_count','reposts_count'))]:
        value = next((record[k] for k in fields if record.get(k) is not None), None)
        if value is not None and re.fullmatch(r'\d+(?:\.\d+)?[万亿wWkK]?\+?', str(value).strip()):
            metrics.append(f'{label} {str(value).strip()}')
    return Item(title[:300], url, content[:16000], kind, published, raw_heat=' · '.join(metrics) or None)


def output_items(platform, folder, maximum):
    records = []
    for path in sorted(folder.rglob('*')):
        if path.suffix not in ('.json', '.jsonl') or 'comment' in path.name.lower() or path.name == 'status.json':
            continue
        try:
            if path.stat().st_size > 10_000_000:
                continue
            text = path.read_text(encoding='utf-8-sig')
            data = [json.loads(line) for line in text.splitlines() if line.strip()] if path.suffix == '.jsonl' else json.loads(text)
            if isinstance(data, list):
                records.extend(x for x in data if isinstance(x, dict))
        except (ValueError, OSError):
            continue
    items = [item for r in records if (item := normalize_record(platform, r))][:maximum]
    return {i.url:i for i in items}, len(records)-len(items)


def record_members(job_id, items, historical=False):
    from .pipeline import canonical_url
    with connection() as c:
        for item in items:
            row = c.execute("SELECT id FROM visible_documents WHERE url=? AND title=? AND duplicate_of IS NULL",
                            (canonical_url(item.url),item.title.strip())).fetchone()
            if row:
                c.execute('INSERT OR IGNORE INTO sample_members(job_id,document_id) VALUES(?,?)',(job_id,row['id']))
                if historical and item.raw_heat:
                    c.execute('UPDATE documents SET raw_heat=? WHERE id=? AND raw_heat IS NULL',(item.raw_heat,row['id']))


def backfill_members():
    jobs=rows("""SELECT id,platform,max_items FROM crawler_jobs j WHERE captured>0 AND
                 NOT EXISTS(SELECT 1 FROM sample_members m WHERE m.job_id=j.id) ORDER BY finished_at DESC""")
    for job in jobs:
        items,_=output_items(job['platform'],config.DB_PATH.parent/'crawler'/job['id'],job['max_items'])
        record_members(job['id'],items.values(),historical=True)


def import_outputs(platform, folder, maximum, detailed=False, job_id=None):
    from .pipeline import ingest
    unique, filtered = output_items(platform, folder, maximum)
    added = ingest('social-'+platform, list(unique.values()))[0]
    if job_id:
        record_members(job_id,unique.values())
    result = {'added':added,'captured':len(unique),'duplicates':len(unique)-added,'filtered':filtered}
    return result if detailed else added


def browser_command(platform, terms, maximum, headed, engine, folder):
    args = [str(crawler_python()), str(config.ROOT/'scripts'/'mediacrawler_runner.py'), '--platform', platform,
            '--lt', 'qrcode', '--type', 'search', '--keywords', terms, '--get_comment', 'false', '--get_media', 'false',
            '--get_sub_comment', 'false', '--save_data_option', 'json', '--save_data_path', str(folder),
            '--crawler_max_notes_count', str(maximum), '--max_concurrency_num', '1', '--headless', 'false' if headed else 'true']
    if engine == 'web':
        profile = config.ROOT/'integrations'/'MediaCrawler'/'browser_data'/f'{platform}_user_data_dir'
        args = [str(crawler_python()),str(config.ROOT/'scripts'/'web_sample.py'),'--platform',platform,'--keywords',terms,
                '--maximum',str(maximum),'--output',str(folder),'--profile',str(profile)] + ([] if headed else ['--headless'])
    return args


def browser_environment(folder):
    env = {k: v for k, v in os.environ.items() if not k.upper().endswith('_PROXY') and k.upper() not in ('LLM_API_KEY','API_TOKEN')}
    env['YUJI_CRAWLER_QR'] = str(folder/'login.png')
    env['PYTHONIOENCODING'] = 'utf-8'
    env['PYTHONUTF8'] = '1'
    return env


async def campaign_browser_sample(platform, terms, maximum, engine):
    if not crawler_python().exists():
        raise ValueError('浏览器环境尚未安装')
    async with runner_lock:
        with TemporaryDirectory(prefix='yuji-campaign-capture-') as path:
            folder = Path(path)
            args=browser_command(platform,terms,maximum,False,engine,folder)
            proc=await asyncio.create_subprocess_exec(*args,cwd=str(config.ROOT/'integrations'/'MediaCrawler'),
                env=browser_environment(folder),stdout=asyncio.subprocess.DEVNULL,stderr=asyncio.subprocess.DEVNULL)
            try:
                await asyncio.wait_for(proc.wait(),timeout=180)
            except asyncio.TimeoutError:
                raise ValueError('等待平台响应超时') from None
            finally:
                if proc.returncode is None:
                    await terminate_process(proc)
            items,_=await asyncio.to_thread(output_items,platform,folder,maximum)
            progress=read_progress(folder)
            if not items:
                raise ValueError(progress.get('message') or '未取得材料，请检查平台采样会话')
            return list(items.values()), bool(proc.returncode or progress.get('phase') in ('error','closed'))


async def run_crawler(job_id, platform, terms, maximum, headed=True, engine=None):
    folder = config.DB_PATH.parent / 'crawler' / job_id
    folder.mkdir(parents=True, exist_ok=True)
    with connection() as c:
        c.execute("UPDATE crawler_jobs SET status='waiting' WHERE id=?", (job_id,))
    async with runner_lock:
        proc = None
        try:
            if job_id in cancelled:
                raise asyncio.CancelledError()
            if not crawler_python().exists():
                raise ValueError('尚未安装 MediaCrawler 独立环境，请运行安装脚本')
            # Upstream receives bounded search terms, no user-controlled shell command.
            job = one('SELECT engine FROM crawler_jobs WHERE id=?',(job_id,))
            engine = engine or job['engine']
            args = browser_command(platform,terms,maximum,headed,engine,folder)
            env = browser_environment(folder)
            with connection() as c:
                c.execute("UPDATE crawler_jobs SET status='running' WHERE id=?", (job_id,))
            proc = await asyncio.create_subprocess_exec(*args, cwd=str(config.ROOT/'integrations'/'MediaCrawler'), env=env,
                                                        stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL)
            processes[job_id] = proc
            try:
                await asyncio.wait_for(proc.wait(), timeout=620 if engine=='web' else 300)
            except asyncio.TimeoutError:
                await terminate_process(proc)
                raise ValueError('等待采样或人工验证超时；请检查任务阶段和登录窗口后重新发起')
            if job_id in cancelled:
                raise asyncio.CancelledError()
            counts = await asyncio.to_thread(import_outputs, platform, folder, maximum, True, job_id)
            added = counts['added']
            progress = read_progress(folder)
            if not counts['captured']:
                detail = progress.get('message','未取得有效帖子；请确认网页搜索结果是否可见')
                if progress.get('error_type'):
                    detail += '（'+progress['error_type']+'）'
                raise ValueError(detail)
            partial = bool(proc.returncode) or progress.get('phase') in ('error','closed')
            with connection() as c:
                c.execute('UPDATE crawler_jobs SET status=?,finished_at=?,imported=?,captured=?,duplicates=?,error=? WHERE id=?', ('partial' if partial else 'completed', now(), added, counts['captured'], counts['duplicates'], '采样中断，但已保留取得的材料' if partial else None, job_id))
                c.execute("UPDATE sources SET last_attempt=?,last_success=?,status='healthy',new_count=?,error=NULL WHERE id=?", (now(), now(), added, 'social-'+platform))
        except asyncio.CancelledError:
            with connection() as c:
                c.execute("UPDATE crawler_jobs SET status='cancelled',finished_at=? WHERE id=?", (now(), job_id))
            raise
        except Exception as exc:
            error = str(exc) if isinstance(exc, ValueError) else '浏览器采集未启动，请检查独立环境'
            with connection() as c:
                c.execute("UPDATE crawler_jobs SET status='failed',finished_at=?,error=? WHERE id=?", (now(), error, job_id))
                c.execute("UPDATE sources SET status='error',error=? WHERE id=?", (error, 'social-'+platform))
        finally:
            if proc and proc.returncode is None:
                await terminate_process(proc)
            processes.pop(job_id, None)
            cancelled.discard(job_id)


def create_job(platform, terms, maximum, engine='mediacrawler'):
    if platform not in ('xhs', 'wb', 'dy'):
        raise ValueError('此平台使用文章巡查或来源适配，不通过 MediaCrawler 搜索')
    if not terms.strip() or len(terms) > 100 or terms.count(',') > 2:
        raise ValueError('每次填写1—3个重点检索词，总长不超过100字')
    if engine not in ('web','mediacrawler'):
        raise ValueError('不支持的采样方式')
    if one("SELECT id FROM crawler_jobs WHERE status IN ('waiting','running')"):
        raise ValueError('已有专题采样运行，请先完成或取消')
    maximum = max(5, min(maximum, 30))
    jid = uuid.uuid4().hex[:16]
    with connection() as c:
        c.execute('INSERT INTO crawler_jobs(id,platform,keywords,status,created_at,max_items,output_dir,engine) VALUES(?,?,?,?,?,?,?,?)', (jid, platform, terms, 'waiting', now(), maximum, str(config.DB_PATH.parent/'crawler'/jid), engine))
    return jid


def read_progress(folder):
    try:
        return json.loads((folder/'status.json').read_text(encoding='utf-8'))
    except (ValueError,OSError):
        return {}


def job_progress(job):
    qr = config.DB_PATH.parent/'crawler'/job['id']/'login.png'
    job['qr'] = 'data:image/png;base64,'+base64.b64encode(qr.read_bytes()).decode() if qr.exists() and job['status'] == 'running' else None
    job['progress'] = read_progress(qr.parent)


def platform_status(q='', offset=0):
    where = " FROM crawler_jobs WHERE deleted_at IS NULL AND (instr(lower(keywords||' '||id||' '||platform||' '||status),lower(?)) OR platform=?)"
    platform = next((key for key,label in PLATFORMS.items() if label==q.strip()),'')
    jobs = rows('SELECT id,platform,keywords,status,created_at,finished_at,imported,max_items,error,engine,captured,duplicates'+where+' ORDER BY created_at DESC,id DESC LIMIT 20 OFFSET ?', (q,platform,offset))
    total = one('SELECT COUNT(*) n'+where,(q,platform))['n']
    for job in jobs:
        job_progress(job)
    return {'installed': crawler_python().exists(), 'jobs': jobs, 'job_total':total, 'platforms': PLATFORMS,
            'profiles': rows('SELECT * FROM social_profiles'),
            'targets': rows('SELECT * FROM article_targets ORDER BY id DESC'),
            'note': '每次最多30条、单并发、不下载视频、不采评论；扫码/验证码由用户完成。公众号采用指定文章巡查，未宣称全平台搜索。'}


async def auto_sample_tick():
    from .intelligence import focus_events
    if one("SELECT id FROM crawler_jobs WHERE status IN ('waiting','running')"):
        return
    for profile in rows('SELECT * FROM social_profiles WHERE auto_enabled=1'):
        if profile['last_run'] and (datetime.now(TZ)-datetime.fromisoformat(profile['last_run'])).total_seconds() < profile['interval_seconds']:
            continue
        if not one("SELECT id FROM crawler_jobs WHERE platform=? AND status='completed' AND imported>0", (profile['platform'],)):
            continue  # Never repeatedly launch login flows without one proven successful collection.
        if one('SELECT COUNT(*)+coalesce((SELECT n FROM removed_jobs WHERE platform=? AND day=?),0) n FROM crawler_jobs WHERE platform=? AND substr(created_at,1,10)=?', (profile['platform'], now()[:10],profile['platform'],now()[:10]))['n'] >= 6:
            continue
        focus = focus_events(1)
        if not focus:
            return
        jid = create_job(profile['platform'], focus[0]['title'][:80], 15)
        with connection() as c:
            c.execute('UPDATE social_profiles SET last_run=? WHERE platform=?', (now(), profile['platform']))
        from .messaging import spawn
        spawn(run_crawler(jid, profile['platform'], focus[0]['title'][:80], 15, headed=False))
        return


async def fetch_wechat_article(url):
    parsed = urlparse(url)
    if parsed.scheme != 'https' or parsed.hostname != 'mp.weixin.qq.com' or parsed.username or parsed.port not in (None,443):
        raise ValueError('公众号巡查只接受 https://mp.weixin.qq.com/ 原文链接')
    async with httpx.AsyncClient(trust_env=False, proxy=config.PROXY, timeout=25, follow_redirects=False) as c:
        r = await c.get(url)
        r.raise_for_status()
    soup = BeautifulSoup(decode(r.content), 'html.parser')
    article = soup.select_one('#js_content')
    heading = soup.select_one('#activity-name') or soup.select_one('meta[property="og:title"]')
    if not article or len(article.get_text(strip=True)) < 40 or not heading:
        raise ValueError('公众号原文未获得有效正文，可能需要验证或文章不可见')
    title = heading.get('content') or heading.get_text(strip=True)
    return Item(clean(title), url, article.get_text('\n', strip=True)[:30000], 'fulltext')


async def collect_target(target):
    from .pipeline import ingest
    try:
        item = await fetch_wechat_article(target['url'])
        added, _ = ingest('social-wechat', [item])
        with connection() as c:
            doc = c.execute("SELECT id,content FROM visible_documents WHERE url=? AND duplicate_of IS NULL", (target['url'],)).fetchone()
            if doc and doc['content'] != item.content:
                c.execute("UPDATE documents SET content=?,content_kind='fulltext' WHERE id=?", (item.content, doc['id']))
                c.execute('INSERT INTO document_versions(document_id,captured_at,content,content_hash) VALUES(?,?,?,?)', (doc['id'], now(), item.content, __import__('hashlib').sha256(item.content.encode()).hexdigest()))
            c.execute("UPDATE article_targets SET last_checked=?,status='healthy',error=NULL WHERE id=?", (now(), target['id']))
            c.execute("UPDATE sources SET status='healthy',last_success=?,last_attempt=?,new_count=? WHERE id='social-wechat'", (now(), now(), added))
        return added
    except Exception as exc:
        error = str(exc) if isinstance(exc, ValueError) else '公众号原文访问失败'
        with connection() as c:
            c.execute("UPDATE article_targets SET last_checked=?,status='error',error=? WHERE id=?", (now(), error, target['id']))
        return 0


async def render_36kr():
    if not crawler_python().exists():
        raise ValueError('36氪需要浏览器环境，尚未安装')
    proc = await asyncio.create_subprocess_exec(str(crawler_python()), str(config.ROOT/'scripts'/'browser_source.py'), stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
    try:
        stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=55)
        data = json.loads(stdout)
        if data.get('error'):
            raise ValueError(data['error'])
        return [Item(e['title'][:300],e['url']) for e in data['items']]
    finally:
        if proc.returncode is None:
            await terminate_process(proc)
