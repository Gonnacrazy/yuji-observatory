"""QR login + bounded command inbox for WeChat iLink and official QQ Bot."""
import asyncio
import base64
import hashlib
import io
import json
import os
import re
import secrets
import time
import uuid
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import urlparse

import httpx
import qrcode
import qrcode.image.svg
from cryptography.fernet import Fernet

from . import config
from .db import TZ, connection, encode, now, one, rows
from .intelligence import daily_report, report_text

ILINK = 'https://ilinkai.weixin.qq.com'
BASE_INFO = {'channel_version': '2.4.8', 'bot_agent': 'Yuji/0.2.0'}
pending = {}
LOGIN_TERMINAL = {'expired', 'failed', 'confirmed', 'binded_redirect', 'verify_code_blocked'}
workers = {}
background = set()


def spawn(coro):
    t = asyncio.create_task(coro)
    background.add(t)
    t.add_done_callback(background.discard)
    return t


def cipher():
    path = config.DB_PATH.parent / 'channel.key'
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        try:
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, 'wb') as f:
                f.write(Fernet.generate_key())
        except FileExistsError:
            pass
    return Fernet(path.read_bytes())


def seal(value):
    return cipher().encrypt(encode(value).encode()).decode()


def unseal(value):
    return json.loads(cipher().decrypt(value.encode()))


def qr_image(value):
    if value.startswith('data:image/'):
        return value
    buffer = io.BytesIO()
    qrcode.make(value, image_factory=qrcode.image.svg.SvgPathImage).save(buffer)
    return 'data:image/svg+xml;base64,' + base64.b64encode(buffer.getvalue()).decode()


def safe_ilink_base(value):
    p = urlparse(value)
    if p.scheme != 'https' or p.username or p.port not in (None, 443) or not (p.hostname == 'ilinkai.weixin.qq.com' or (p.hostname or '').endswith('.weixin.qq.com')):
        raise ValueError('微信服务返回了非预期的 API 地址，已拒绝保存登录')
    return f'https://{p.hostname}'


def app_headers():
    return {'iLink-App-Id': 'bot', 'iLink-App-ClientVersion': str((2 << 16) | (4 << 8) | 8)}


def ilink_headers(token=''):
    headers = {**app_headers(), 'AuthorizationType': 'ilink_bot_token', 'X-WECHAT-UIN': base64.b64encode(str(secrets.randbits(32)).encode()).decode()}
    if token:
        headers['Authorization'] = 'Bearer ' + token
    return headers


async def request_json(method, url, **kwargs):
    async with httpx.AsyncClient(trust_env=False, proxy=config.PROXY, timeout=40) as client:
        response = await client.request(method, url, **kwargs)
        response.raise_for_status()
        data = response.json()
        if data.get('ret', 0) != 0 or data.get('errcode', 0) != 0:
            code = data.get('ret') or data.get('errcode')
            raise ValueError(f'平台返回错误码 {code}')
        return data


async def start_login(provider):
    if provider not in ('wechat', 'qq'):
        raise ValueError('不支持的消息平台')
    if len([p for p in pending.values() if p['status'] not in LOGIN_TERMINAL]) >= 3:
        raise ValueError('已有登录正在进行，请先完成或等待过期')
    login_id = uuid.uuid4().hex
    state = {'id': login_id, 'provider': provider, 'status': 'starting', 'created': time.monotonic(), 'qr': None, 'error': None, 'pin': ''}
    pending[login_id] = state
    if provider == 'wechat':
        try:
            data = await request_json('POST', ILINK + '/ilink/bot/get_bot_qrcode?bot_type=3', headers=ilink_headers(), json={'local_token_list': []})
        except Exception:
            state.update({'status': 'failed', 'error': '微信二维码获取失败，请稍后重试'})
            raise
        if not data.get('qrcode') or not data.get('qrcode_img_content'):
            state['status'] = 'failed'
            raise ValueError('微信未返回二维码，请稍后重试')
        state.update({'status': 'wait', 'qr': qr_image(data['qrcode_img_content']), 'code': data['qrcode']})
        state['task'] = spawn(poll_wechat_login(state))
    else:
        helper = config.ROOT / 'integrations' / 'qq-login' / 'login.mjs'
        if not (helper.parent / 'node_modules').exists():
            state['status'] = 'failed'
            raise ValueError('QQ 连接器未安装，请运行 integrations/qq-login 下的 npm ci')
        state['task'] = spawn(poll_qq_login(state, helper))
    return public_login(state)


def public_login(state):
    return {k: state.get(k) for k in ('id', 'provider', 'status', 'qr', 'error', 'channel_id')}


def save_channel(provider, credentials, owner, account_id):
    cid = provider + ':' + hashlib.sha256(account_id.encode()).hexdigest()[:16]
    credentials['owner'] = owner
    with connection() as c:
        c.execute('''INSERT INTO channels(id,provider,display_name,credentials,created_at) VALUES(?,?,?,?,?)
            ON CONFLICT(id) DO UPDATE SET credentials=excluded.credentials,enabled=1,status='connected',last_error=NULL''',
                  (cid, provider, ('微信' if provider == 'wechat' else 'QQ')+' · '+account_id[-6:], seal(credentials), now()))
    ensure_worker(cid)
    return cid


async def poll_wechat_login(state):
    host = ILINK
    try:
        while time.monotonic()-state['created'] < 300:
            params = {'qrcode': state['code']}
            if state['pin']:
                params['verify_code'] = state['pin']
                state['pin'] = ''
            try:
                data = await request_json('GET', host+'/ilink/bot/get_qrcode_status', params=params, headers=app_headers())
            except httpx.TimeoutException:
                continue
            status = data.get('status', 'wait')
            state['status'] = status
            if status == 'confirmed':
                if not all(data.get(k) for k in ('bot_token', 'ilink_bot_id', 'ilink_user_id')):
                    raise ValueError('扫码已确认但凭据不完整，请重新登录')
                state['channel_id'] = save_channel('wechat', {'token': data['bot_token'], 'base': safe_ilink_base(data.get('baseurl') or ILINK)}, data['ilink_user_id'], data['ilink_bot_id'])
                return
            if status == 'scaned_but_redirect' and data.get('redirect_host'):
                host = safe_ilink_base('https://' + data['redirect_host'])
            if status in ('expired', 'verify_code_blocked', 'binded_redirect'):
                state['error'] = '二维码已失效或已绑定到其他实例，请重新发起绑定'
                return
            await asyncio.sleep(2)
        state['status'] = 'expired'
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        state.update({'status': 'failed', 'error': str(exc) if isinstance(exc, ValueError) else '微信登录网络请求失败，请重试'})


async def poll_qq_login(state, helper):
    proc = None
    try:
        proc = await asyncio.create_subprocess_exec('node', str(helper), stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
        async with asyncio.timeout(310):
            while line := await proc.stdout.readline():
                if not line.startswith(b'YUJI:'):
                    continue
                data = json.loads(line[5:])
                if data['type'] == 'qr':
                    state.update({'qr': qr_image(data['url']), 'status': 'wait'})
                elif data['type'] == 'credentials':
                    creds = data['credentials'][0]
                    if not all(creds.get(k) for k in ('appId', 'appSecret', 'userOpenid')):
                        raise ValueError('QQ 返回的凭据缺少扫码用户标识，未开放未授权会话')
                    state['channel_id'] = save_channel('qq', {'app_id': creds['appId'], 'secret': creds['appSecret']}, creds['userOpenid'], creds['appId'])
                    state['status'] = 'confirmed'
                    return
                elif data['type'] == 'error':
                    raise ValueError(data['message'])
        if state['status'] != 'confirmed':
            state.update({'status': 'failed', 'error': 'QQ 扫码未完成，请重试'})
    except Exception as exc:
        state.update({'status': 'failed', 'error': str(exc) if isinstance(exc, ValueError) else 'QQ 登录超时或网络失败'})
    finally:
        if proc and proc.returncode is None:
            proc.terminate()
            await proc.wait()


def enqueue(channel_id, peer, message_id, command, context):
    channel = one('SELECT * FROM channels WHERE id=? AND enabled=1', (channel_id,))
    if not channel or peer != unseal(channel['credentials'])['owner']:
        return False
    event_key = hashlib.sha256((channel_id+'|'+str(message_id)).encode()).hexdigest()
    command = command.strip()[:300]
    if command not in ('舆论', '舆情', '情报', '订阅', '取消订阅', '帮助'):
        command = '帮助'
    with connection() as c:
        cur = c.execute('INSERT OR IGNORE INTO inbox(channel_id,peer_id,event_key,command,context,created_at) VALUES(?,?,?,?,?,?)', (channel_id, peer, event_key, command, seal(context), now()))
        if not cur.rowcount:
            return False
        c.execute('''INSERT INTO chat_sessions(channel_id,peer_id,context,last_activity) VALUES(?,?,?,?)
            ON CONFLICT(channel_id,peer_id) DO UPDATE SET context=excluded.context,last_activity=excluded.last_activity''', (channel_id, peer, seal(context), now()))
    return True


async def wechat_loop(channel):
    credentials = unseal(channel['credentials'])
    while True:
        current = one('SELECT * FROM channels WHERE id=?', (channel['id'],))
        if not current['enabled']:
            return
        try:
            data = await request_json('POST', credentials['base']+'/ilink/bot/getupdates', headers=ilink_headers(credentials['token']),
                                      json={'get_updates_buf': current['cursor'], 'base_info': BASE_INFO})
            for m in data.get('msgs', []):
                if m.get('message_type') != 1 or not m.get('message_id'):
                    continue
                text = ''.join(i.get('text_item', {}).get('text', '') for i in m.get('item_list', []) if i.get('type') == 1)
                enqueue(channel['id'], m.get('from_user_id', ''), m['message_id'], text, {'context_token': m.get('context_token', '')})
            with connection() as c:
                c.execute("UPDATE channels SET cursor=?,status='connected',last_error=NULL,last_activity=? WHERE id=?", (data.get('get_updates_buf') or current['cursor'], now(), channel['id']))
            await asyncio.sleep(1)
        except httpx.TimeoutException:
            continue
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            error = str(exc) if isinstance(exc, ValueError) else '微信连接中断，稍后重连'
            with connection() as c:
                c.execute("UPDATE channels SET status='reconnecting',last_error=? WHERE id=?", (error, channel['id']))
            await asyncio.sleep(3600 if '-14' in error else 20)


async def qq_access(credentials):
    if credentials.get('expires', 0) > time.time()+60:
        return credentials['access_token']
    data = await request_json('POST', 'https://bots.qq.com/app/getAppAccessToken', json={'appId': credentials['app_id'], 'clientSecret': credentials['secret']})
    credentials.update({'access_token': data['access_token'], 'expires': time.time()+int(data['expires_in'])})
    return credentials['access_token']


async def qq_loop(channel):
    import websockets
    credentials = unseal(channel['credentials'])
    while one('SELECT enabled FROM channels WHERE id=?', (channel['id'],))['enabled']:
        heartbeat = None
        try:
            token = await qq_access(credentials)
            gateway = await request_json('GET', 'https://api.sgroup.qq.com/gateway', headers={'Authorization': 'QQBot '+token})
            url = gateway['url']
            if urlparse(url).scheme != 'wss' or not (urlparse(url).hostname or '').endswith('.qq.com'):
                raise ValueError('QQ 网关地址不符合预期')
            async with websockets.connect(url, proxy=None, max_size=2_000_000) as ws:
                hello = json.loads(await ws.recv())
                seq = None

                async def beat():
                    while True:
                        await ws.send(encode({'op': 1, 'd': seq}))
                        await asyncio.sleep(hello['d']['heartbeat_interval']/1000)

                await ws.send(encode({'op': 2, 'd': {'token': 'QQBot '+token, 'intents': 1 << 25, 'shard': [0, 1], 'properties': {'os': 'windows', 'browser': 'Yuji', 'device': 'Yuji'}}}))
                heartbeat = spawn(beat())
                with connection() as c:
                    c.execute("UPDATE channels SET status='connected',last_error=NULL WHERE id=?", (channel['id'],))
                async for raw in ws:
                    data = json.loads(raw)
                    seq = data.get('s', seq)
                    if data.get('op') in (7, 9):
                        break
                    if data.get('t') == 'C2C_MESSAGE_CREATE':
                        d = data['d']
                        enqueue(channel['id'], d['author'].get('user_openid', ''), d['id'], d.get('content', ''), {'msg_id': d['id'], 'received_at': now()})
        except asyncio.CancelledError:
            raise
        except Exception:
            with connection() as c:
                c.execute("UPDATE channels SET status='reconnecting',last_error='QQ 网关中断，稍后重连' WHERE id=?", (channel['id'],))
        finally:
            if heartbeat:
                heartbeat.cancel()
        await asyncio.sleep(20)


async def send_text(channel, peer, text, context):
    credentials = unseal(channel['credentials'])
    if channel['provider'] == 'wechat':
        if not context.get('context_token'):
            raise ValueError('微信缺少会话 context_token，请先在手机发送一条消息')
        await request_json('POST', credentials['base']+'/ilink/bot/sendmessage', headers=ilink_headers(credentials['token']), json={
            'msg': {'from_user_id': '', 'to_user_id': peer, 'client_id': uuid.uuid4().hex, 'message_type': 2, 'message_state': 2,
                    'context_token': context['context_token'], 'item_list': [{'type': 1, 'text_item': {'text': text}}]}, 'base_info': BASE_INFO})
    else:
        if not context.get('msg_id') or (datetime.now(TZ)-datetime.fromisoformat(context['received_at'])).total_seconds() > 3500:
            raise ValueError('QQ 被动回复窗口已过，请在手机重新发送“舆论”')
        token = await qq_access(credentials)
        await request_json('POST', f'https://api.sgroup.qq.com/v2/users/{peer}/messages', headers={'Authorization': 'QQBot '+token},
                           json={'content': text, 'msg_type': 0, 'msg_id': context['msg_id'], 'msg_seq': 1})


async def process_inbox(row):
    channel = one('SELECT * FROM channels WHERE id=?', (row['channel_id'],))
    report = None
    try:
        if not channel or not channel['enabled']:
            raise ValueError('通道已暂停')
        command = row['command']
        if command in ('舆论', '舆情', '情报'):
            report = await daily_report('intelligence' if command == '情报' else 'opinion')
            text = report_text(report)
        elif command in ('订阅', '取消订阅'):
            enabled = command == '订阅'
            if enabled and channel['provider'] == 'qq':
                text = 'QQ 主动推送受平台限制，请发送“舆论”或“情报”按需获取；未开启定时推送。'
            else:
                with connection() as c:
                    c.execute('UPDATE chat_sessions SET subscribed=? WHERE channel_id=? AND peer_id=?', (int(enabled), channel['id'], row['peer_id']))
                text = '已订阅每天北京时间9点的舆情观察；会话令牌失效时需重新发消息激活。' if enabled else '已取消每日订阅。'
        else:
            text = '舆迹已连接。发送：\n舆论：今日重点舆情观察（规则筛选，零模型 Token）\n情报：撰写重点情报（有模型时按预算调用）\n订阅 / 取消订阅：微信每日9点推送\n仅处理这些明确指令，不执行远程命令。'
        await send_text(channel, row['peer_id'], text, unseal(row['context']))
        with connection() as c:
            c.execute("UPDATE inbox SET status='submitted',result=? WHERE id=?", (text, row['id']))
            c.execute('INSERT INTO outbox(channel_id,peer_id,created_at,status,command,report_id) VALUES(?,?,?,?,?,?)', (channel['id'], row['peer_id'], now(), 'submitted', command, report['id'] if report else None))
    except Exception as exc:
        error = str(exc) if isinstance(exc, ValueError) else '网络或平台发送失败；未标记为送达'
        with connection() as c:
            c.execute("UPDATE inbox SET status='failed',error=? WHERE id=?", (error, row['id']))
            c.execute('INSERT INTO outbox(channel_id,peer_id,created_at,status,command,error) VALUES(?,?,?,?,?,?)', (row['channel_id'], row['peer_id'], now(), 'failed', row['command'], error))


async def mail_worker():
    while True:
        for row in rows("SELECT * FROM inbox WHERE status='pending' ORDER BY id LIMIT 5"):
            with connection() as c:
                c.execute("UPDATE inbox SET status='processing' WHERE id=?", (row['id'],))
            await process_inbox(row)
        current = datetime.now(TZ)
        for session in rows('SELECT s.*,c.provider FROM chat_sessions s JOIN channels c ON c.id=s.channel_id WHERE s.subscribed=1 AND c.enabled=1'):
            if current.hour == session['digest_hour'] and session['last_digest'] != current.date().isoformat() and session['provider'] == 'wechat':
                enqueue(session['channel_id'], session['peer_id'], 'daily:'+current.date().isoformat(), '舆论', unseal(session['context']))
                with connection() as c:
                    c.execute('UPDATE chat_sessions SET last_digest=? WHERE id=?', (current.date().isoformat(), session['id']))
        await asyncio.sleep(3)


def ensure_worker(cid):
    if cid in workers and not workers[cid].done():
        return
    channel = one('SELECT * FROM channels WHERE id=? AND enabled=1', (cid,))
    if channel:
        workers[cid] = spawn(wechat_loop(channel) if channel['provider'] == 'wechat' else qq_loop(channel))


async def start_services():
    with connection() as c:
        c.execute("UPDATE inbox SET status='pending' WHERE status='processing'")
    for ch in rows('SELECT id FROM channels WHERE enabled=1'):
        ensure_worker(ch['id'])
    spawn(mail_worker())


async def stop_services():
    for t in list(background):
        t.cancel()
    await asyncio.gather(*list(background), return_exceptions=True)
    workers.clear()
    pending.clear()


def channel_status():
    channels = rows('SELECT id,provider,display_name,enabled,status,last_error,last_activity,created_at FROM channels ORDER BY created_at DESC')
    for ch in channels:
        ch['sessions'] = [{**s, 'peer_id': '…'+s['peer_id'][-6:]} for s in rows('SELECT id,peer_id,last_activity,subscribed,digest_hour,last_digest FROM chat_sessions WHERE channel_id=?', (ch['id'],))]
    return {'channels': channels, 'outbox': [{**r, 'peer_id': '…'+r['peer_id'][-6:]} for r in rows('SELECT * FROM outbox ORDER BY id DESC LIMIT 30')],
            'note': '扫码后请先在手机发送“帮助”。微信定时推送依赖有效会话上下文；平台接收不等于手机已送达。QQ 当前仅实现私聊被动回复。'}
