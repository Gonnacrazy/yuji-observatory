"""Run upstream MediaCrawler in its own environment and capture login QR locally."""
import base64
import os
import runpy
import sys
import json
import logging
import traceback
import importlib
import asyncio
import time
from urllib.parse import urlparse
from pathlib import Path

root = Path(__file__).resolve().parents[1]
repo = root / 'integrations' / 'MediaCrawler'
os.chdir(repo)
sys.path.insert(0, str(repo))
import config
config.ENABLE_CDP_MODE = False
config.ENABLE_GET_WORDCLOUD = False
config.ENABLE_GET_MEDIA = False
# Monitoring should prefer new posts, rather than years-old popular examples.
config.SORT_TYPE = 'time_descending'
config.PUBLISH_TIME_TYPE = 1
config.WEIBO_SEARCH_TYPE = 'real_time'
from tools import utils
from tools import httpx_util

# The host's NO_PROXY may contain bare IPv6 (::1), which httpx treats as an
# invalid port. Explicitly configured MediaCrawler proxies still work.
original_http_client = httpx_util.make_async_client
def isolated_http_client(**kwargs):
    kwargs['trust_env'] = False
    return original_http_client(**kwargs)
httpx_util.make_async_client = isolated_http_client


def save_qr(value):
    body = value.split(',', 1)[-1]
    path = Path(os.environ['YUJI_CRAWLER_QR'])
    path.write_bytes(base64.b64decode(body))


utils.show_qrcode = save_qr

# Retain stages and exception types, never raw response bodies/cookies/headers.
status_path = Path(os.environ['YUJI_CRAWLER_QR']).parent/'status.json'
history = []
def record(phase, message, **extra):
    if not history or history[-1] != {'phase':phase,'message':message}:
        history.append({'phase':phase,'message':message})
    status_path.write_text(json.dumps({'phase':phase,'message':message,'history':history[-20:],**extra},ensure_ascii=False),encoding='utf-8')

class SampleLimitReached(Exception):
    pass

counter = 0
maximum = int(sys.argv[sys.argv.index('--crawler_max_notes_count')+1]) if '--crawler_max_notes_count' in sys.argv else 15
platform = sys.argv[sys.argv.index('--platform')+1]
store_name,callback_name = {'xhs':('xhs','update_xhs_note'),'dy':('douyin','update_douyin_aweme'),'wb':('weibo','update_weibo_note')}[platform]
store = importlib.import_module('store.'+store_name)
original_store = getattr(store,callback_name)
async def bounded_store(*args,**kwargs):
    global counter
    await original_store(*args,**kwargs)
    counter += 1
    record('collecting',f'已取得{counter}条材料',captured=counter)
    if counter >= maximum:
        raise SampleLimitReached()
setattr(store,callback_name,bounded_store)

if platform == 'wb':
    # Upstream hard-codes one CSS class and exits(0) when the QR node changes.
    # Keep the normal sign-in page visible instead, without automating verification.
    from media_platform.weibo.login import WeiboLogin
    async def browser_weibo_login(self):
        before={c['name']:c['value'] for c in await self.browser_context.cookies() if c['name'] in ('SUB','SSOLoginState')}
        await self.context_page.goto(self.weibo_sso_login_url,wait_until='domcontentloaded',timeout=40000)
        record('waiting_user','微博需要本人登录：请在独立浏览器完成扫码或验证；不会因找不到旧版二维码节点立即退出')
        began=time.monotonic()
        while time.monotonic()-began < (25 if config.HEADLESS else 180):
            current={c['name']:c['value'] for c in await self.browser_context.cookies() if c['name'] in ('SUB','SSOLoginState')}
            host=urlparse(self.context_page.url).hostname or ''
            if current.get('SSOLoginState') and (current!=before or host in ('weibo.com','www.weibo.com','m.weibo.cn')):
                record('login','微博网页登录状态已变化，继续检查搜索结果')
                return
            locator=self.context_page.locator('img[class*="qrcode"],img[src*="qrcode"],img.w-full.h-full,canvas').first
            try:
                if await locator.count() and await locator.is_visible():
                    await locator.screenshot(path=os.environ['YUJI_CRAWLER_QR'],timeout=2000)
            except Exception:
                pass
            await asyncio.sleep(2)
        record('waiting_user','微博尚未获得有效登录状态。请使用有窗口的手动采样完成本人登录；也可选择“正常网页采样”读取桌面搜索页')
        raise ValueError('WeiboManualLoginRequired')
    WeiboLogin.login_by_qrcode = browser_weibo_login

class StageLog(logging.Handler):
    def emit(self, entry):
        msg = entry.getMessage().lower()
        if 'login' in msg:
            record('login','正在检查登录状态；需要时请在浏览器完成验证')
        elif 'search' in msg and ('begin' in msg or 'keyword' in msg):
            record('search','已经进入关键词搜索阶段')
        elif entry.levelno >= logging.ERROR:
            record('upstream_error','上游适配器记录错误；尚未取得有效材料', component=entry.filename+':'+str(entry.lineno))

utils.logger.handlers.clear()
utils.logger.propagate = False
utils.logger.addHandler(StageLog())
try:
    record('opening','启动MediaCrawler独立浏览器')
    runpy.run_path(str(repo / 'main.py'), run_name='__main__')
    record('finished',f'采样进程正常结束，取得{counter}条材料',captured=counter)
except SampleLimitReached:
    record('finished',f'已达到{maximum}条上限，正常结束采样',captured=counter)
except Exception as exc:
    deepest=exc
    if hasattr(exc,'last_attempt'):
        deepest=exc.last_attempt.exception() or exc
    frames=[{'file':Path(f.filename).name,'line':f.lineno,'function':f.name} for f in traceback.extract_tb(exc.__traceback__)[-8:]]
    record('error','MediaCrawler执行失败；错误类型及调用位置已保留',error_type=type(deepest).__name__,trace=frames)
    raise SystemExit(1)
