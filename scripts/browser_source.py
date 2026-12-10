"""Normal browser rendering for public 36kr pages; no CAPTCHA solving."""
import asyncio
import json
import sys
from urllib.parse import urljoin

from playwright.async_api import async_playwright


async def main():
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True)
        try:
            page = await browser.new_page()
            await page.goto('https://36kr.com/newsflashes', wait_until='domcontentloaded', timeout=30000)
            try:
                await page.locator('a[href*="/newsflashes/"]').first.wait_for(timeout=15000)
            except Exception:
                print(json.dumps({'error': '36氪浏览器仍未获得公开快讯列表，可能需要人工验证；未生成替代数据'}))
                return
            entries = await page.locator('a[href*="/newsflashes/"]').evaluate_all('(links) => links.map(a=>({title:a.innerText,url:a.href})).filter(x=>x.title.length>5)')
            print(json.dumps({'items': entries[:30]}, ensure_ascii=True))
        finally:
            await browser.close()


asyncio.run(main())
