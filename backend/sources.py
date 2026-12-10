import json
import re
from dataclasses import dataclass
from datetime import datetime
from urllib.parse import urljoin, urlparse

import feedparser
import httpx
from bs4 import BeautifulSoup

from . import config
from .db import TZ, connection


@dataclass
class Item:
    title: str
    url: str
    content: str = ''
    content_kind: str = 'headline'
    published_at: str | None = None
    rank: int | None = None
    raw_heat: str | None = None


# These are candidate public sources, not guaranteed platform API contracts.
DEFAULT_SOURCES = [
    ('baidu', '百度热搜', '热点发现', 'baidu', 'https://top.baidu.com/board?tab=realtime', 600),
    ('toutiao', '今日头条热点', '热点发现', 'toutiao', 'https://www.toutiao.com/hot-event/hot-board/?origin=toutiao_pc', 600),
    ('weibo', '微博热搜', '热点发现', 'weibo', 'https://weibo.com/ajax/side/hotSearch', 900),
    ('chinanews', '中新网·即时新闻', '新闻资讯', 'rss', 'https://www.chinanews.com.cn/rss/scroll-news.xml', 600),
    ('chinanews-china', '中新网·国内', '新闻资讯', 'rss', 'https://www.chinanews.com.cn/rss/china.xml', 900),
    ('chinanews-society', '中新网·社会', '新闻资讯', 'rss', 'https://www.chinanews.com.cn/rss/society.xml', 900),
    ('chinanews-finance', '中新网·财经', '新闻资讯', 'rss', 'https://www.chinanews.com.cn/rss/finance.xml', 900),
    ('securelist', 'Securelist · 威胁研究', '网安通报', 'rss', 'https://securelist.com/feed/', 3600),
    ('ithome', 'IT之家·科技', '新闻资讯', 'rss', 'https://www.ithome.com/rss/', 900),
    ('xinhua', '新华网·首页', '新闻资讯', 'dated_links', 'https://www.news.cn/', 900),
    ('guancha', '观察者网·首页', '新闻资讯', 'dated_links', 'https://www.guancha.cn/', 900),
    ('jiemian', '界面新闻·快讯', '新闻资讯', 'jiemian', 'https://www.jiemian.com/lists/4.html', 900),
    ('piyao', '中国互联网联合辟谣平台', '权威回应', 'piyao', 'https://www.piyao.org.cn/', 1200),
    ('36kr', '36氪·快讯', '新闻资讯', '36kr', 'https://36kr.com/newsflashes', 900),
]


def register_sources():
    with connection() as c:
        for sid, name, category, kind, url, interval in DEFAULT_SOURCES:
            c.execute('INSERT OR IGNORE INTO sources(id,name,category,kind,url,interval_seconds) VALUES(?,?,?,?,?,?)',
                      (sid, name, category, kind, url, max(interval, config.COLLECT_INTERVAL)))
        feeds = json.loads(__import__('os').getenv('EXTRA_FEEDS_JSON', '[]'))
        for f in feeds:
            if urlparse(f['url']).scheme not in ('https', 'http'):
                raise ValueError('RSS URL must use http(s)')
            c.execute('INSERT OR IGNORE INTO sources(id,name,category,kind,url,interval_seconds) VALUES(?,?,?,?,?,?)',
                      (f['id'], f['name'], f.get('category', '新闻资讯'), 'rss', f['url'], config.COLLECT_INTERVAL))
        c.execute("INSERT OR IGNORE INTO sources(id,name,category,kind,url,enabled,status) VALUES('manual','人工补录','补充材料','manual','',0,'manual')")


def decode(body: bytes) -> str:
    for encoding in ('utf-8-sig', 'gb18030'):
        try:
            return body.decode(encoding)
        except UnicodeDecodeError:
            pass
    return body.decode('utf-8', errors='replace')


def clean(text: str) -> str:
    return re.sub(r'\s+', ' ', BeautifulSoup(text, 'html.parser').get_text(' ', strip=True)).strip()


def valid_link(url: str) -> bool:
    return urlparse(url).scheme in ('http', 'https') and bool(urlparse(url).hostname)


def parse_rss(body: bytes, url: str) -> list[Item]:
    feed = feedparser.parse(body)
    items = []
    for e in feed.entries[:100]:
        link = urljoin(url, e.get('link', ''))
        title = clean(e.get('title', ''))
        if not title or not valid_link(link):
            continue
        dt = e.get('published_parsed') or e.get('updated_parsed')
        published = datetime(*dt[:6], tzinfo=__import__('datetime').timezone.utc).astimezone(TZ).isoformat() if dt else None
        body_text = clean(e.get('summary', ''))
        items.append(Item(title, link, body_text[:10000], 'excerpt' if body_text else 'headline', published))
    return items


def parse_source(source: dict, body: bytes) -> list[Item]:
    kind, url = source['kind'], source['url']
    if kind == 'rss':
        return parse_rss(body, url)
    text = decode(body)
    if kind in ('toutiao', 'weibo'):
        data = json.loads(text)
        entries = data.get('data', []) if kind == 'toutiao' else data.get('data', {}).get('realtime', [])
        items = []
        for n, e in enumerate(entries[:60], 1):
            title = e.get('Title') if kind == 'toutiao' else e.get('word')
            link = e.get('Url') if kind == 'toutiao' else 'https://s.weibo.com/weibo?q=' + __import__('urllib.parse', fromlist=['quote']).quote(title or '')
            if title and link and valid_link(link):
                items.append(Item(title, link, rank=n, raw_heat=str(e.get('HotValue', e.get('num', ''))) or None))
        return items
    soup = BeautifulSoup(text, 'html.parser')
    if kind == 'baidu':
        items = []
        blocks = soup.select('[data-rank-body]') or soup.select('[class*="category-wrap"]')
        for n, block in enumerate(blocks, 1):
            title = block.select_one('[data-rank-title-text]') or block.select_one('[class*="c-single-text-ellipsis"]')
            anchor = block if block.name == 'a' else block.select_one('a[href]')
            if title and anchor:
                desc = block.select_one('[data-rank-desc]') or block.select_one('[class*="hot-desc"]')
                heat = block.select_one('[class*="hot-index"]')
                items.append(Item(title.get_text(strip=True), urljoin(url, anchor['href']), clean(str(desc)) if desc else '',
                                  'excerpt' if desc else 'headline', rank=n, raw_heat=heat.get_text(strip=True) if heat else None))
        return items
    if kind == 'piyao':
        items, seen = [], set()
        for a in soup.select('a[href]'):
            link = urljoin(url, a['href'])
            title = a.get_text(strip=True)
            match = re.search(r'/(20\d{6})/[^/]+/(?:c|index)\.html', link)
            if match and len(title) >= 8 and link not in seen:
                seen.add(link)
                published = datetime.strptime(match[1], '%Y%m%d').replace(tzinfo=TZ).isoformat()
                items.append(Item(title, link, published_at=published))
        return sorted(items, key=lambda i: i.published_at or '', reverse=True)[:45]
    if kind == 'dated_links':
        items, seen = [], set()
        for a in soup.select('a[href]'):
            link = urljoin(url, a['href'])
            title = a.get_text(strip=True)
            match = re.search(r'/(20\d{2})_?(\d{2})_?(\d{2})(?:_|/)', link)
            if match and len(title) >= 10 and link not in seen:
                seen.add(link)
                try:
                    published = datetime(*(int(n) for n in match.groups()), tzinfo=TZ).isoformat()
                except ValueError:
                    continue
                items.append(Item(title, link, published_at=published))
        return sorted(items, key=lambda i: i.published_at or '', reverse=True)[:80]
    if kind == 'jiemian':
        items, seen = [], set()
        for a in soup.select('a[href]'):
            link, title = urljoin(url, a['href']), a.get_text(strip=True)
            if re.search(r'jiemian\.com/article/\d+\.html', link) and len(title) >= 10 and link not in seen:
                seen.add(link)
                items.append(Item(title, link))
        return items[:60]
    if kind == '36kr':
        script = soup.find('script', id='__NEXT_DATA__')
        if not script:
            raise ValueError('源站未提供可解析快讯列表，可能返回验证页面；未将其视为成功')
        data = json.loads(script.string or script.get_text())
        found = []

        def walk(obj):
            if isinstance(obj, dict):
                if obj.get('widgetTitle') and (obj.get('itemId') or obj.get('id')):
                    found.append(obj)
                for v in obj.values():
                    walk(v)
            elif isinstance(obj, list):
                for v in obj:
                    walk(v)

        walk(data)
        return [Item(clean(e['widgetTitle']), f"https://36kr.com/newsflashes/{e.get('itemId') or e['id']}", clean(e.get('widgetContent', '')), 'excerpt') for e in found[:50]]
    raise ValueError('Unknown source adapter')


async def fetch_source(source: dict) -> list[Item]:
    async with httpx.AsyncClient(timeout=22, follow_redirects=True, trust_env=False, proxy=config.PROXY,
                                 headers={'User-Agent': 'YujiCourseProject/0.1 (public-source monitoring; low-frequency)', 'Accept': '*/*'}) as client:
        response = await client.get(source['url'])
        response.raise_for_status()
        if len(response.content) > 8_000_000:
            raise ValueError('来源响应超出8MB上限')
        try:
            items = parse_source(source, response.content)
        except ValueError:
            if source['kind'] != '36kr':
                raise
            from .collectors import render_36kr
            items = await render_36kr()
        items = [i for i in items if valid_link(i.url) and len(i.title) >= 4]
        if not items:
            raise ValueError('未解析到有效条目，可能是源结构变化或验证页')
        return items
