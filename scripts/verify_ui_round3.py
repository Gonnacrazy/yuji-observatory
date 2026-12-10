"""Local browser QA; token stays in memory and is never printed."""
import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from backend import config
import sqlite3
from playwright.async_api import async_playwright


async def main():
    out=config.ROOT/'data'/'qa-v03';out.mkdir(parents=True,exist_ok=True)
    errors=[]
    async with async_playwright() as p:
        browser=await p.chromium.launch(headless=True)
        context=await browser.new_context(viewport={'width':1600,'height':1050},device_scale_factor=1)
        await context.add_init_script('sessionStorage.setItem("yuji-token",'+json.dumps(config.API_TOKEN)+')')
        page=await context.new_page()
        page.on('pageerror',lambda e:errors.append(type(e).__name__+':'+str(e)[:180]))
        await page.goto('http://127.0.0.1:8765/',wait_until='networkidle')
        await page.get_by_role('button',name='关系星图',exact=True).click()
        await page.locator('.graph-controls').wait_for()
        await page.wait_for_timeout(1600)
        await page.screenshot(path=str(out/'graph.png'),full_page=True)
        await page.get_by_label('图谱布局').select_option('time')
        await page.wait_for_timeout(500)
        await page.get_by_role('button',name='平台专题采样',exact=True).click()
        await page.locator('.crawler-job').first.wait_for()
        await page.screenshot(path=str(out/'sampling.png'),full_page=True)
        await page.get_by_role('button',name='自主巡寻',exact=True).click()
        await page.get_by_role('button',name='保存巡寻设置').wait_for()
        await page.screenshot(path=str(out/'patrol.png'),full_page=True)
        await page.locator('.sidebar nav button').filter(has_text='事件中心').click()
        db=sqlite3.connect(config.DB_PATH)
        row=db.execute('SELECT e.title FROM events e JOIN documents d ON d.event_id=e.id GROUP BY e.id HAVING COUNT(*)>=4 ORDER BY e.id DESC LIMIT 1').fetchone();db.close()
        await page.locator('.search-input input').fill(row[0])
        await page.wait_for_timeout(1000)
        await page.locator('.event-title').first.click()
        await page.get_by_role('button',name='发展白板',exact=True).click()
        await page.locator('.board-node').first.wait_for()
        positions=await page.locator('.board-node').evaluate_all('nodes=>nodes.map(n=>({x:parseFloat(n.style.left),y:parseFloat(n.style.top)}))')
        assert len(positions)>=4
        assert len({n['y'] for n in positions})==1
        assert all(positions[i]['x']<positions[i+1]['x'] for i in range(len(positions)-1))
        await page.screenshot(path=str(out/'timeline.png'),full_page=True)
        await browser.close()
    result={'runtime_errors':errors,'timeline_nodes':len(positions),'single_row':True,'strictly_increasing_x':True,'screenshots':['graph.png','sampling.png','patrol.png','timeline.png']}
    (out/'result.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(result,ensure_ascii=True))
    assert not errors


asyncio.run(main())
