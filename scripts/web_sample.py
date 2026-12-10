"""Bounded sampling of pages the owner can view in a dedicated browser.

No private API calls, signature emulation, CAPTCHA solving or browser stealth.
Only rendered post links and responses caused by normal page navigation are read.
"""
import argparse
import asyncio
import json
import re
import time
from pathlib import Path
from urllib.parse import quote, urlparse

from playwright.async_api import async_playwright


from web_records import response_records


async def run(args):
    folder = Path(args.output)
    folder.mkdir(parents=True, exist_ok=True)
    status_path = folder/'status.json'
    records, keys, tasks, history = [], set(), set(), []
    count_responses = 0

    def status(phase, message, **extra):
        if not history or history[-1] != {'phase': phase, 'message': message}:
            history.append({'phase': phase, 'message': message})
        value = {'phase': phase, 'message': message, 'captured': len(records), 'responses': count_responses, 'history': history[-18:], **extra}
        temp = status_path.with_suffix('.tmp')
        temp.write_text(json.dumps(value, ensure_ascii=False), encoding='utf-8')
        temp.replace(status_path)

    def add(items):
        for item in items:
            if len(records) >= args.maximum:
                break
            url = item.get('note_url') or item.get('aweme_url')
            text = item.get('title') or item.get('desc') or item.get('content') or ''
            if not url or len(text.strip()) < 4 or url in keys:
                continue
            keys.add(url)
            records.append(item)
        (folder/'web_contents.json').write_text(json.dumps(records, ensure_ascii=False), encoding='utf-8')

    async def response(r):
        nonlocal count_responses
        try:
            host = urlparse(r.url).hostname or ''
            allowed = {'xhs': ('xiaohongshu.com',), 'wb': ('weibo.cn','weibo.com'), 'dy': ('douyin.com',)}[args.platform]
            if not any(host == d or host.endswith('.'+d) for d in allowed) or 'json' not in r.headers.get('content-type', ''):
                return
            # Ignore home feeds, identities, comments and account endpoints.
            if 'search' not in urlparse(r.url).path and 'container/getIndex' not in r.url:
                return
            if int(r.headers.get('content-length', '0') or 0) > 4_000_000:
                return
            data = await r.json()
            count_responses += 1
            add(response_records(args.platform, data))
        except Exception:
            pass

    async with async_playwright() as p:
        status('opening', '正在打开独立浏览器；复用该平台已保存的登录状态')
        context = await p.chromium.launch_persistent_context(args.profile, headless=args.headless, viewport={'width':1280,'height':850})
        page = context.pages[0] if context.pages else await context.new_page()
        def watch_response(r):
            task = asyncio.create_task(response(r));tasks.add(task);task.add_done_callback(tasks.discard)
        page.on('response', watch_response)
        urls = {'xhs': 'https://www.xiaohongshu.com/search_result?keyword=', 'wb': 'https://s.weibo.com/weibo?q=', 'dy': 'https://www.douyin.com/search/'}
        try:
            for term in args.keywords.split(',')[:3]:
                if len(records) >= args.maximum:
                    break
                target = urls[args.platform]+quote(term.strip())
                status('navigating', '正在打开平台正常搜索页面')
                try:
                    await page.goto(target, wait_until='domcontentloaded', timeout=40000)
                except Exception as exc:
                    status('waiting_user', '页面加载未完成，请在采样窗口检查网络或验证；完成后点击继续', error_type=type(exc).__name__)
                status('page_ready','搜索页已打开；若未显示帖子，请检查登录和网页验证',page_host=urlparse(page.url).hostname,page_path=urlparse(page.url).path)
                started, scrolled, last_count = time.monotonic(), 0, 0
                while time.monotonic()-started < (35 if args.headless else 180):
                    if page.is_closed():
                        status('closed', '采样窗口已关闭；已取得的材料仍会导入')
                        return
                    if args.platform == 'wb':
                        cards = await page.locator('.card-wrap[mid]').evaluate_all("els=>els.map(e=>({content:(e.querySelector('.txt')?.innerText||''),note_url:'https://m.weibo.cn/detail/'+e.getAttribute('mid'),_content_kind:'excerpt'}))")
                        add(cards)
                    else:
                        selector = 'a[href*="/explore/"],a[href*="/search_result/"]' if args.platform == 'xhs' else 'a[href*="/video/"],a[href*="/note/"]'
                        cards = await page.locator(selector).evaluate_all("els=>els.map(a=>({url:a.href,title:(a.innerText||a.closest('section')?.querySelector('.title')?.innerText||a.querySelector('img')?.alt||''),_content_kind:'headline'}))")
                        for card in cards:
                            host = urlparse(card['url']).hostname or ''
                            path = urlparse(card['url']).path
                            pattern = r'^/(?:explore|search_result)/[a-fA-F0-9]{24}$' if args.platform == 'xhs' else r'^/(?:video|note)/\d+$'
                            if re.match(pattern, path):
                                card['note_url'] = 'https://'+host+path
                                add([card])
                    if len(records) >= args.maximum:
                        break
                    if records:
                        status('collecting', f'已获取{len(records)}条可见材料；继续读取当前页面')
                        if scrolled < 2:
                            await page.mouse.wheel(0, 650);scrolled += 1
                        elif len(records) == last_count and time.monotonic()-started > 18:
                            break
                        last_count = len(records)
                    elif time.monotonic()-started > 12:
                        status('waiting_user', '尚未取得帖子。若网页要求登录或验证码，请本人完成，再点击“继续采样”；窗口最多等待3分钟')
                    signal = folder/'continue.signal'
                    if signal.exists():
                        signal.unlink()
                        await page.goto(target, wait_until='domcontentloaded', timeout=40000)
                        status('navigating', '已收到继续指令，重新读取搜索页面')
                    await asyncio.sleep(2)
            status('finished' if records else 'no_results', f'已取得{len(records)}条真实材料' if records else '当前搜索页未取得可见帖子；请检查登录、人工验证、页面是否有结果。未将空结果视为成功。')
        except Exception as exc:
            status('error', '网页采样中断，可查看错误类型与失败阶段后重试', error_type=type(exc).__name__)
        finally:
            if tasks:
                await asyncio.gather(*list(tasks), return_exceptions=True)
            await context.close()


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--platform', choices=['xhs','wb','dy'], required=True)
    parser.add_argument('--keywords', required=True)
    parser.add_argument('--maximum', type=int, default=10)
    parser.add_argument('--output', required=True)
    parser.add_argument('--profile', required=True)
    parser.add_argument('--headless', action='store_true')
    args = parser.parse_args()
    try:
        asyncio.run(run(args))
    except Exception as exc:
        folder=Path(args.output);folder.mkdir(parents=True,exist_ok=True)
        (folder/'status.json').write_text(json.dumps({'phase':'error','message':'浏览器未能启动或正常关闭','error_type':type(exc).__name__}),encoding='utf-8')
        raise SystemExit(1)
