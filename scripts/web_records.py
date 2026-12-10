"""Normalize only post text and permalinks; discard account/profile fields."""
import re


def response_records(platform, data):
    if not isinstance(data, dict):
        return []
    out = []
    if platform == 'xhs':
        for item in (data.get('data') or {}).get('items', []):
            card = item.get('note_card') or {}
            nid = item.get('id')
            if not nid or not card:
                continue
            out.append({'title': card.get('display_title') or card.get('title') or card.get('desc'),
                        'desc': card.get('desc', ''), 'liked_count': (card.get('interact_info') or {}).get('liked_count'), 'note_url': 'https://www.xiaohongshu.com/explore/'+str(nid), '_content_kind': 'excerpt'})
    elif platform == 'dy':
        for item in data.get('data') or []:
            cards = [item.get('aweme_info')] if item.get('aweme_info') else (item.get('aweme_mix_info') or {}).get('mix_items', [])
            for card in cards:
                if not isinstance(card, dict) or not card.get('aweme_id'):
                    continue
                out.append({'desc': card.get('desc', ''), 'aweme_url': 'https://www.douyin.com/'+('note/' if card.get('aweme_type') == 68 else 'video/')+str(card['aweme_id']),
                            'digg_count': (card.get('statistics') or {}).get('digg_count'), 'comment_count': (card.get('statistics') or {}).get('comment_count'), 'share_count': (card.get('statistics') or {}).get('share_count'), 'create_time': card.get('create_time'), '_content_kind': 'platform_text'})
    elif platform == 'wb':
        def walk(cards):
            for card in cards or []:
                m = card.get('mblog') or {}
                if m.get('id'):
                    out.append({'attitudes_count':m.get('attitudes_count'), 'comments_count':m.get('comments_count'), 'reposts_count':m.get('reposts_count'), 'content': re.sub('<[^>]+>', '', m.get('text', '')), 'note_url': 'https://m.weibo.cn/detail/'+str(m['id']), '_content_kind': 'excerpt'})
                walk(card.get('card_group'))
        walk((data.get('data') or data).get('cards'))
    return out

