"""Persistent routing for Chat Completions model tasks."""
import os
import re
from dataclasses import dataclass, field
from urllib.parse import urlsplit

from cryptography.fernet import Fernet, InvalidToken
from pydantic import BaseModel, Field, SecretStr

from . import config
from .db import connection

LEGACY_ID = 'legacy'


class ProfileInput(BaseModel):
    id: str = Field(pattern=r'^[a-zA-Z0-9_-]{1,64}$')
    label: str = Field(max_length=80)
    base_url: str = Field(max_length=500)
    model: str = Field(max_length=150)
    api_key: SecretStr = SecretStr('')
    in_pool: bool = False


class PoolInput(BaseModel):
    enabled: bool = False
    default_id: str | None = None
    profiles: list[ProfileInput] = Field(max_length=20)


@dataclass(frozen=True)
class Route:
    label: str
    base_url: str
    model: str
    api_key: str = field(repr=False)


def _state(c):
    pool = c.execute('SELECT enabled,default_id,cursor FROM model_pool WHERE singleton=1').fetchone()
    if pool:
        profiles = [dict(row) for row in c.execute('SELECT * FROM model_profiles ORDER BY position')]
        for profile in profiles:
            profile['has_key'] = bool(profile['encrypted_key'])
        return bool(pool['enabled']), pool['default_id'], pool['cursor'], profiles
    profile = dict(id=LEGACY_ID, label='原有配置', base_url=config.LLM_BASE, model=config.LLM_MODEL,
                   encrypted_key=None, has_key=bool(config.LLM_KEY), in_pool=False)
    if config.LLM_BASE or config.LLM_MODEL or config.LLM_KEY:
        return False, LEGACY_ID, 0, [profile]
    return False, None, 0, []


def ready(profile):
    return bool(profile and profile['base_url'] and profile['model'] and profile['has_key'])


def default_profile(pool):
    return next((p for p in pool['profiles'] if p['id'] == pool['default_id']), None)


def active_profiles(pool):
    if pool['enabled']:
        return [p for p in pool['profiles'] if p['in_pool'] and ready(p)]
    default = default_profile(pool)
    return [default] if ready(default) else []


def settings(c=None):
    if c is None:
        with connection() as conn:
            conn.execute('BEGIN')
            return settings(conn)
    enabled, default_id, _, profiles = _state(c)
    fields = ('id', 'label', 'base_url', 'model', 'has_key', 'in_pool')
    return {'enabled': enabled, 'default_id': default_id,
            'profiles': [{k: bool(p[k]) if k == 'in_pool' else p[k] for k in fields} for p in profiles]}


def configured(c=None):
    return bool(active_profiles(settings(c)))


def cache_tag(c=None):
    return [(p['base_url'], p['model']) for p in active_profiles(settings(c))]


def _cipher(*, create=False):
    path = config.DB_PATH.parent / 'model.key'
    if create and not path.exists():
        # Saves run within an immediate SQLite transaction.
        with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), 'wb') as keyfile:
            keyfile.write(Fernet.generate_key())
    try:
        return Fernet(path.read_bytes())
    except (OSError, ValueError):
        raise ValueError('无法读取模型密钥保护文件，请检查 Windows 后端数据目录') from None


def _base_url(value):
    value = value.strip().rstrip('/')
    if not value:
        return ''
    try:
        parts = urlsplit(value)
        local = parts.hostname in ('127.0.0.1', 'localhost', '::1')
        if (parts.scheme == 'https' or (parts.scheme == 'http' and local and parts.port)) and parts.hostname \
                and parts.username is None and parts.password is None and not parts.query and not parts.fragment \
                and not re.search(r'[\s\\?#]', value):
            if parts.port is None or parts.port > 0:
                return value
    except ValueError:
        pass
    raise ValueError('模型接口应使用 HTTPS 或带端口的本机 HTTP 地址，且地址中不可包含凭据、查询参数和片段')


def _updated_profiles(inputs, previous):
    saved = []
    for profile in inputs:
        before = previous.get(profile.id, {})
        label = profile.label.strip()
        if not label:
            raise ValueError('请为每组模型配置填写名称')
        base_url = _base_url(profile.base_url)
        api_key = profile.api_key.get_secret_value().strip()
        if len(api_key) > 1000 or not api_key.isascii() or any(ch.isspace() for ch in api_key):
            raise ValueError(f'「{label}」的 API Key 格式有误')
        encrypted = before.get('encrypted_key') or ''
        if api_key:
            encrypted = _cipher(create=True).encrypt(api_key.encode()).decode()
        elif before.get('has_key'):
            if base_url and before['base_url'] and urlsplit(base_url).netloc != urlsplit(before['base_url']).netloc:
                raise ValueError(f'「{label}」更换了接口主机，请重新填写 API Key')
            if before.get('encrypted_key') is None:
                encrypted = _cipher(create=True).encrypt(config.LLM_KEY.encode()).decode()
        saved.append(dict(id=profile.id, label=label, base_url=base_url, model=profile.model.strip(),
                          encrypted_key=encrypted, has_key=bool(encrypted), in_pool=profile.in_pool))
    return saved


def _save(c, data, previous):
    before_enabled, _, cursor, before = previous
    ids = {p.id for p in data.profiles}
    if len(ids) != len(data.profiles):
        raise ValueError('模型配置编号重复')
    if (ids and data.default_id not in ids) or (not ids and data.default_id is not None):
        raise ValueError('请选择有效的默认模型配置')
    profiles = _updated_profiles(data.profiles, {p['id']: p for p in before})
    participants = [p for p in profiles if p['in_pool']]
    if data.enabled:
        if not participants:
            raise ValueError('启用轮询前，请至少选择一组模型加入轮询')
        for profile in participants:
            if not ready(profile):
                raise ValueError(f'请先为「{profile["label"]}」填写 Base URL、模型名称和 API Key')
    if not before_enabled or not data.enabled or [p['id'] for p in participants] != [p['id'] for p in before if p['in_pool']]:
        cursor = 0
    c.execute('DELETE FROM model_profiles')
    c.executemany('INSERT INTO model_profiles VALUES (?,?,?,?,?,?,?)',
                  [(p['id'], pos, p['label'], p['base_url'], p['model'], p['encrypted_key'], p['in_pool'])
                   for pos, p in enumerate(profiles)])
    c.execute('INSERT OR REPLACE INTO model_pool VALUES (1,?,?,?)', (data.enabled, data.default_id, cursor))


def save(data):
    with connection() as c:
        c.execute('BEGIN IMMEDIATE')
        _save(c, data, _state(c))


def save_default(base_url, model, api_key):
    """Support the single-model settings payload used by older frontends."""
    with connection() as c:
        c.execute('BEGIN IMMEDIATE')
        state = _state(c)
        enabled, default_id, _, profiles = state
        if not profiles:
            default_id = LEGACY_ID
            profiles = [dict(id=default_id, label='默认配置', base_url='', model='', in_pool=False)]
        entries = [ProfileInput(**p) for p in profiles]
        for entry in entries:
            if entry.id == default_id:
                if base_url is not None:
                    entry.base_url = base_url
                if model is not None:
                    entry.model = model
                entry.api_key = api_key
        _save(c, PoolInput(enabled=enabled, default_id=default_id, profiles=entries), state)


def next_route(c):
    """Select and advance using the caller's budget reservation transaction."""
    enabled, default_id, cursor, profiles = _state(c)
    active = active_profiles({'enabled': enabled, 'default_id': default_id, 'profiles': profiles})
    if not active:
        raise ValueError('当前没有可用的模型配置')
    profile = active[cursor % len(active)]
    encrypted = profile['encrypted_key']
    try:
        api_key = config.LLM_KEY if encrypted is None else _cipher().decrypt(encrypted.encode()).decode()
    except InvalidToken:
        raise ValueError('模型 API Key 无法解密，请在设置中重新填写') from None
    if enabled:
        c.execute('UPDATE model_pool SET cursor=? WHERE singleton=1', ((cursor + 1) % len(active),))
    return Route(profile['label'], profile['base_url'], profile['model'], api_key)
