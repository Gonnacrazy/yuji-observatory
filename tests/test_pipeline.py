import asyncio
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta

import pytest

from backend import config
from backend.agents import budget, follow_event, reserve, run_agent, validate_analysis
from backend.db import TZ, connection, one, rows
from backend.pipeline import canonical_url, create_task, event_list, ingest
from backend.sources import Item, parse_source


def test_rss_preserves_publication_time_and_excerpt():
    body = b'''<rss version="2.0"><channel><item><title>Real article</title><link>https://example.org/news/1</link><pubDate>Mon, 30 Nov 2026 12:00:00 GMT</pubDate><description>&lt;p&gt;Excerpt&lt;/p&gt;</description></item></channel></rss>'''
    items = parse_source({'kind': 'rss', 'url': 'https://example.org/rss'}, body)
    assert items[0].published_at == '2026-11-30T20:00:00+08:00'
    assert items[0].content_kind == 'excerpt'
    assert items[0].content == 'Excerpt'


def test_baidu_adapter_supports_current_dom_and_no_invented_time():
    body = '<a data-rank-body="1" href="https://www.baidu.com/s?wd=test"><span data-rank-title-text>测试事件标题</span><span data-rank-desc>来源描述</span></a>'.encode()
    item = parse_source({'kind': 'baidu', 'url': 'https://top.baidu.com/'}, body)[0]
    assert item.title == '测试事件标题'
    assert item.rank == 1
    assert item.published_at is None


def test_captcha_is_not_parsed_as_news():
    assert parse_source({'kind': 'baidu', 'url': 'https://top.baidu.com/'}, b'<html>Verify you are human</html>') == []


def test_repeat_collection_keeps_one_document_and_rank_history():
    first = Item('某商场经营状态通报', 'https://example.org/a?utm_source=one', rank=4)
    assert ingest('baidu', [first])[0] == 1
    first.url, first.rank = 'https://example.org/a?utm_source=two', 2
    assert ingest('baidu', [first])[0] == 0
    assert one('SELECT COUNT(*) n FROM documents')['n'] == 1
    assert one('SELECT COUNT(*) n FROM observations')['n'] == 2
    assert one('SELECT rank FROM documents')['rank'] == 2


def test_broad_shared_keywords_do_not_merge_unrelated_events():
    ingest('manual', [Item('北京学校开展食品安全检查', 'https://example.org/a'), Item('上海医院开展消防安全演练', 'https://example.org/b')])
    assert one('SELECT COUNT(*) n FROM events')['n'] == 2


def test_same_article_across_feeds_is_one_document_with_both_source_links():
    item = Item('同一原文在不同频道重复出现', 'https://example.org/same')
    ingest('chinanews', [item])
    assert ingest('chinanews-society', [item])[0] == 0
    assert one('SELECT COUNT(*) n FROM documents')['n'] == 1
    assert one('SELECT COUNT(*) n FROM document_sources')['n'] == 2


def test_similar_official_titles_with_different_people_do_not_merge():
    ingest('manual', [Item('张三当选某自治区党委书记', 'https://example.org/1'), Item('李四当选某自治区党委常委', 'https://example.org/2')])
    assert one('SELECT COUNT(*) n FROM events')['n'] == 2


def test_same_person_with_different_title_wording_can_merge():
    ingest('manual', [Item('张三当选内蒙古自治区党委书记', 'https://example.org/1'), Item('张三当选中共内蒙古自治区委员会书记', 'https://example.org/2')])
    assert one('SELECT COUNT(*) n FROM events')['n'] == 1


def test_old_publication_stays_active_until_manually_archived():
    past = (datetime.now(TZ)-timedelta(days=40)).isoformat()
    ingest('chinanews', [Item('历史新闻不应进入实时榜单', 'https://example.org/old', published_at=past)])
    assert len(event_list()) == 1
    assert one('SELECT archived FROM documents')['archived'] == 0


def test_forced_event_import_does_not_create_orphan_event():
    _, ids = ingest('manual', [Item('原始事件标题用于补录', 'https://example.org/1')])
    eid = next(iter(ids))
    ingest('manual', [Item('完全不同表述的相关后续材料', 'https://example.org/2')], eid)
    assert one('SELECT COUNT(*) n FROM events')['n'] == 1
    assert one('SELECT COUNT(*) n FROM documents WHERE event_id=?', (eid,))['n'] == 2


def test_unknown_citations_rejected():
    with pytest.raises(ValueError):
        validate_analysis({'summary': '概述', 'findings': [{'text': '内容', 'evidence_ids': [999]}]}, [1])


def test_budget_reservation_is_atomic_across_workers(monkeypatch):
    from backend import config
    monkeypatch.setattr(config, 'LLM_BASE', 'https://mock.invalid/v1')
    monkeypatch.setattr(config, 'LLM_MODEL', 'test-model')
    monkeypatch.setattr(config, 'LLM_KEY', 'test-key')
    ids = [create_task('brief'), create_task('brief')]

    def attempt(tid):
        try:
            reserve(tid, 8000)
            return True
        except ValueError:
            return False

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sum(pool.map(attempt, ids)) == 1
    assert budget()['reserved'] == 8000


def test_no_key_produces_explicit_non_ai_index_with_zero_usage():
    _, ids = ingest('manual', [Item('测试材料及来源说明', 'https://example.org/1', '仅为测试证据')])
    eid = next(iter(ids))
    task = create_task('brief', eid)
    asyncio.run(run_agent(task, eid, 'brief', ''))
    result = one('SELECT * FROM tasks WHERE id=?', (task,))
    assert result['status'] == 'completed'
    assert 'evidence_only' in result['result']
    assert result['input_tokens'] + result['output_tokens'] == 0


def test_followup_uses_id_cursor_even_when_timestamps_equal():
    _, ids = ingest('manual', [Item('某事件原始材料', 'https://example.org/1')])
    eid = next(iter(ids))
    asyncio.run(follow_event(create_task('followup', eid), eid))
    ingest('manual', [Item('某事件新增材料', 'https://example.org/2')], eid)
    # Force the exact same wall-clock timestamp as the previous revision.
    with connection() as c:
        t = c.execute('SELECT created_at FROM revisions ORDER BY id DESC LIMIT 1').fetchone()[0]
        c.execute('UPDATE documents SET collected_at=?', (t,))
    task = create_task('followup', eid)
    asyncio.run(follow_event(task, eid))
    import json
    result = json.loads(one('SELECT result FROM tasks WHERE id=?', (task,))['result'])
    assert len(result['new_documents']) == 1
    assert budget()['used'] == 0


def test_url_normalization_keeps_search_identity():
    assert canonical_url('https://EXAMPLE.org/s?q=hello&utm_medium=x#top') == 'https://example.org/s?q=hello'
