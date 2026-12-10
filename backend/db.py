import json
import sqlite3
from contextvars import ContextVar
from contextlib import contextmanager
from datetime import datetime, timezone, timedelta

from . import config

display_bounds = ContextVar("display_bounds", default=None)

TZ = timezone(timedelta(hours=8))


def now() -> str:
    return datetime.now(TZ).isoformat(timespec='seconds')


@contextmanager
def connection():
    config.DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(config.DB_PATH, timeout=15)
    conn.row_factory = sqlite3.Row
    conn.execute('PRAGMA foreign_keys=ON')
    if display_bounds.get():
        start, stop = display_bounds.get()
        conn.create_function('range_start',0,lambda:start,deterministic=True)
        conn.create_function('range_stop',0,lambda:stop,deterministic=True)
        conn.execute('CREATE TEMP VIEW visible_events AS SELECT * FROM main.visible_events WHERE first_seen>=range_start() AND first_seen<range_stop()')
        conn.execute('CREATE TEMP VIEW visible_documents AS SELECT d.* FROM main.visible_documents d JOIN visible_events e ON e.id=d.event_id')
    try:
        yield conn
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db():
    with connection() as c:
        c.execute('PRAGMA journal_mode=WAL')
        c.executescript('''
        CREATE TABLE IF NOT EXISTS sources (
            id TEXT PRIMARY KEY, name TEXT NOT NULL, category TEXT NOT NULL,
            kind TEXT NOT NULL, url TEXT NOT NULL, enabled INTEGER NOT NULL DEFAULT 1,
            interval_seconds INTEGER NOT NULL DEFAULT 600,
            status TEXT NOT NULL DEFAULT 'pending', last_attempt TEXT, last_success TEXT,
            latest_published TEXT, error TEXT, fetched_count INTEGER NOT NULL DEFAULT 0,
            new_count INTEGER NOT NULL DEFAULT 0, latency_ms INTEGER NOT NULL DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS events (
            id INTEGER PRIMARY KEY, title TEXT NOT NULL, category TEXT NOT NULL,
            keywords TEXT NOT NULL, first_seen TEXT NOT NULL, last_seen TEXT NOT NULL,
            watched INTEGER NOT NULL DEFAULT 0, watch_interval INTEGER NOT NULL DEFAULT 1800,
            last_followup TEXT, status TEXT NOT NULL DEFAULT '观察中'
        );
        CREATE TABLE IF NOT EXISTS documents (
            id INTEGER PRIMARY KEY, source_id TEXT NOT NULL REFERENCES sources(id),
            event_id INTEGER NOT NULL REFERENCES events(id), title TEXT NOT NULL,
            url TEXT NOT NULL, content TEXT NOT NULL DEFAULT '', content_kind TEXT NOT NULL,
            published_at TEXT, collected_at TEXT NOT NULL, last_seen TEXT NOT NULL,
            fingerprint TEXT NOT NULL UNIQUE, rank INTEGER, raw_heat TEXT
        );
        CREATE INDEX IF NOT EXISTS idx_docs_event ON documents(event_id);
        CREATE INDEX IF NOT EXISTS idx_docs_collected ON documents(collected_at);
        CREATE TABLE IF NOT EXISTS observations (
            id INTEGER PRIMARY KEY, document_id INTEGER NOT NULL REFERENCES documents(id),
            observed_at TEXT NOT NULL, rank INTEGER, raw_heat TEXT
        );
        CREATE TABLE IF NOT EXISTS source_runs (
            id INTEGER PRIMARY KEY, source_id TEXT NOT NULL REFERENCES sources(id),
            started_at TEXT NOT NULL, finished_at TEXT NOT NULL, status TEXT NOT NULL,
            fetched INTEGER NOT NULL, added INTEGER NOT NULL, error TEXT
        );
        CREATE TABLE IF NOT EXISTS tasks (
            id TEXT PRIMARY KEY, event_id INTEGER REFERENCES events(id), kind TEXT NOT NULL,
            status TEXT NOT NULL, created_at TEXT NOT NULL, finished_at TEXT,
            question TEXT NOT NULL DEFAULT '', steps TEXT NOT NULL DEFAULT '[]',
            result TEXT, error TEXT, input_tokens INTEGER NOT NULL DEFAULT 0,
            output_tokens INTEGER NOT NULL DEFAULT 0, reserved_tokens INTEGER NOT NULL DEFAULT 0,
            model TEXT, usage_estimated INTEGER NOT NULL DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS model_pool (
            singleton INTEGER PRIMARY KEY CHECK (singleton=1),
            enabled INTEGER NOT NULL, default_id TEXT, cursor INTEGER NOT NULL DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS model_profiles (
            id TEXT PRIMARY KEY, position INTEGER NOT NULL, label TEXT NOT NULL,
            base_url TEXT NOT NULL, model TEXT NOT NULL, encrypted_key TEXT NOT NULL,
            in_pool INTEGER NOT NULL
        );
        CREATE TABLE IF NOT EXISTS revisions (
            id INTEGER PRIMARY KEY, event_id INTEGER NOT NULL REFERENCES events(id),
            task_id TEXT REFERENCES tasks(id), created_at TEXT NOT NULL, kind TEXT NOT NULL,
            content TEXT NOT NULL, evidence_ids TEXT NOT NULL, document_count INTEGER NOT NULL,
            document_cursor INTEGER NOT NULL DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS claims (
            id INTEGER PRIMARY KEY, event_id INTEGER NOT NULL REFERENCES events(id),
            statement TEXT NOT NULL, status TEXT NOT NULL DEFAULT '待核验',
            note TEXT NOT NULL DEFAULT '', evidence_ids TEXT NOT NULL DEFAULT '[]',
            origin TEXT NOT NULL DEFAULT 'manual', updated_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS claim_history (
            id INTEGER PRIMARY KEY, claim_id INTEGER NOT NULL REFERENCES claims(id),
            created_at TEXT NOT NULL, status TEXT NOT NULL, note TEXT NOT NULL,
            evidence_ids TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS document_versions (
            id INTEGER PRIMARY KEY, document_id INTEGER NOT NULL REFERENCES documents(id),
            captured_at TEXT NOT NULL, content TEXT NOT NULL, content_hash TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS document_sources (
            document_id INTEGER NOT NULL REFERENCES documents(id),
            source_id TEXT NOT NULL REFERENCES sources(id),
            first_seen TEXT NOT NULL, last_seen TEXT NOT NULL,
            PRIMARY KEY(document_id,source_id)
        );
        CREATE TABLE IF NOT EXISTS event_changes (
            id INTEGER PRIMARY KEY, event_id INTEGER NOT NULL REFERENCES events(id),
            related_event_id INTEGER REFERENCES events(id), kind TEXT NOT NULL,
            created_at TEXT NOT NULL, note TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS graph_relations (
            id INTEGER PRIMARY KEY, source_event_id INTEGER NOT NULL REFERENCES events(id),
            target_event_id INTEGER NOT NULL REFERENCES events(id), relation TEXT NOT NULL,
            note TEXT NOT NULL, evidence_ids TEXT NOT NULL, created_at TEXT NOT NULL,
            enabled INTEGER NOT NULL DEFAULT 1
        );
        CREATE TABLE IF NOT EXISTS daily_reports (
            id INTEGER PRIMARY KEY, cache_key TEXT NOT NULL UNIQUE, created_at TEXT NOT NULL,
            kind TEXT NOT NULL, title TEXT NOT NULL, content TEXT NOT NULL, task_id TEXT REFERENCES tasks(id)
        );
        CREATE TABLE IF NOT EXISTS channels (
            id TEXT PRIMARY KEY, provider TEXT NOT NULL, display_name TEXT NOT NULL,
            credentials TEXT NOT NULL, enabled INTEGER NOT NULL DEFAULT 1,
            status TEXT NOT NULL DEFAULT 'connected', cursor TEXT NOT NULL DEFAULT '',
            last_error TEXT, last_activity TEXT, created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS chat_sessions (
            id INTEGER PRIMARY KEY, channel_id TEXT NOT NULL REFERENCES channels(id),
            peer_id TEXT NOT NULL, context TEXT NOT NULL DEFAULT '', last_activity TEXT NOT NULL,
            subscribed INTEGER NOT NULL DEFAULT 0, digest_hour INTEGER NOT NULL DEFAULT 9,
            last_digest TEXT, UNIQUE(channel_id,peer_id)
        );
        CREATE TABLE IF NOT EXISTS inbox (
            id INTEGER PRIMARY KEY, channel_id TEXT NOT NULL REFERENCES channels(id),
            peer_id TEXT NOT NULL, event_key TEXT NOT NULL UNIQUE, command TEXT NOT NULL,
            context TEXT NOT NULL DEFAULT '', status TEXT NOT NULL DEFAULT 'pending',
            created_at TEXT NOT NULL, result TEXT, error TEXT
        );
        CREATE TABLE IF NOT EXISTS outbox (
            id INTEGER PRIMARY KEY, channel_id TEXT NOT NULL REFERENCES channels(id),
            peer_id TEXT NOT NULL, created_at TEXT NOT NULL, status TEXT NOT NULL,
            command TEXT NOT NULL, report_id INTEGER, error TEXT
        );
        CREATE TABLE IF NOT EXISTS crawler_jobs (
            id TEXT PRIMARY KEY, platform TEXT NOT NULL, keywords TEXT NOT NULL, status TEXT NOT NULL,
            created_at TEXT NOT NULL, finished_at TEXT, imported INTEGER NOT NULL DEFAULT 0,
            max_items INTEGER NOT NULL, error TEXT, output_dir TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS article_targets (
            id INTEGER PRIMARY KEY, platform TEXT NOT NULL DEFAULT 'wechat', url TEXT NOT NULL UNIQUE,
            enabled INTEGER NOT NULL DEFAULT 1, last_checked TEXT, status TEXT NOT NULL DEFAULT 'pending', error TEXT
        );
        CREATE TABLE IF NOT EXISTS social_profiles (
            platform TEXT PRIMARY KEY, auto_enabled INTEGER NOT NULL DEFAULT 0,
            last_run TEXT, interval_seconds INTEGER NOT NULL DEFAULT 7200
        );
        CREATE TABLE IF NOT EXISTS patrol_settings (
            id INTEGER PRIMARY KEY CHECK(id=1), enabled INTEGER NOT NULL DEFAULT 0,
            topics TEXT NOT NULL DEFAULT '["food","fraud","weather"]',
            platforms TEXT NOT NULL DEFAULT '["xhs","wb","dy"]',
            interval_seconds INTEGER NOT NULL DEFAULT 7200, max_items INTEGER NOT NULL DEFAULT 10,
            last_run TEXT, cursor INTEGER NOT NULL DEFAULT 0
        );
        INSERT OR IGNORE INTO patrol_settings(id) VALUES(1);
        CREATE TABLE IF NOT EXISTS patrol_reports (
            id INTEGER PRIMARY KEY, created_at TEXT NOT NULL, content TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS patrol_runs (
            id INTEGER PRIMARY KEY, kind TEXT NOT NULL, status TEXT NOT NULL,
            created_at TEXT NOT NULL, finished_at TEXT, options TEXT NOT NULL,
            progress TEXT NOT NULL DEFAULT '{}', error TEXT,
            analysis_id INTEGER REFERENCES patrol_reports(id),
            agent_id TEXT REFERENCES tasks(id) ON DELETE SET NULL
        );
        CREATE TABLE IF NOT EXISTS patrol_plans (
            id INTEGER PRIMARY KEY, name TEXT NOT NULL, options TEXT NOT NULL,
            created_at TEXT NOT NULL, last_run TEXT, stopped_at TEXT
        );
        CREATE TABLE IF NOT EXISTS patrol_reviews (
            id INTEGER PRIMARY KEY AUTOINCREMENT, run_id INTEGER NOT NULL REFERENCES patrol_runs(id),
            analysis_id INTEGER NOT NULL REFERENCES patrol_reports(id),
            kind TEXT NOT NULL, status TEXT NOT NULL, created_at TEXT NOT NULL,
            counts TEXT NOT NULL, error TEXT, agent_id TEXT REFERENCES tasks(id) ON DELETE SET NULL
        );
        ''')
        # Small additive migrations keep local data when upgrading an existing checkout.
        columns = {r[1] for r in c.execute('PRAGMA table_info(revisions)')}
        if 'document_cursor' not in columns:
            c.execute('ALTER TABLE revisions ADD COLUMN document_cursor INTEGER NOT NULL DEFAULT 0')
        columns = {r[1] for r in c.execute('PRAGMA table_info(documents)')}
        if 'archived' not in columns:
            c.execute('ALTER TABLE documents ADD COLUMN archived INTEGER NOT NULL DEFAULT 0')
        if 'duplicate_of' not in columns:
            c.execute('ALTER TABLE documents ADD COLUMN duplicate_of INTEGER REFERENCES documents(id)')
        c.execute('CREATE INDEX IF NOT EXISTS idx_docs_url_title ON documents(url,title)')
        c.execute('''UPDATE documents SET duplicate_of=(SELECT MIN(d2.id) FROM documents d2 WHERE d2.url=documents.url AND d2.title=documents.title)
                     WHERE id!=(SELECT MIN(d2.id) FROM documents d2 WHERE d2.url=documents.url AND d2.title=documents.title)''')
        c.execute('''INSERT OR IGNORE INTO document_sources(document_id,source_id,first_seen,last_seen)
                     SELECT COALESCE(duplicate_of,id),source_id,collected_at,last_seen FROM documents''')
        event_columns = {r[1] for r in c.execute('PRAGMA table_info(events)')}
        if 'board_layout' not in event_columns:
            c.execute("ALTER TABLE events ADD COLUMN board_layout TEXT NOT NULL DEFAULT '{}' ")
        crawler_columns = {r[1] for r in c.execute('PRAGMA table_info(crawler_jobs)')}
        for name,definition in [('engine',"TEXT NOT NULL DEFAULT 'mediacrawler'"),('captured','INTEGER NOT NULL DEFAULT 0'),('duplicates','INTEGER NOT NULL DEFAULT 0')]:
            if name not in crawler_columns:
                c.execute(f'ALTER TABLE crawler_jobs ADD COLUMN {name} {definition}')
        for table in ('events', 'documents','crawler_jobs'):
            existing = {r[1] for r in c.execute(f'PRAGMA table_info({table})')}
            if 'deleted_at' not in existing:
                c.execute(f'ALTER TABLE {table} ADD COLUMN deleted_at TEXT')
        if 'keywords' not in {r[1] for r in c.execute('PRAGMA table_info(patrol_settings)')}:
            c.execute("ALTER TABLE patrol_settings ADD COLUMN keywords TEXT NOT NULL DEFAULT '[\"信访\",\"举报\"]'")
        if 'source_ids' not in {r[1] for r in c.execute('PRAGMA table_info(patrol_settings)')}:
            c.execute("ALTER TABLE patrol_settings ADD COLUMN source_ids TEXT NOT NULL DEFAULT '[]'")
        if 'custom_topics' not in {r[1] for r in c.execute('PRAGMA table_info(patrol_settings)')}:
            c.execute("ALTER TABLE patrol_settings ADD COLUMN custom_topics TEXT NOT NULL DEFAULT '[]'")
            c.execute("ALTER TABLE patrol_settings ADD COLUMN keyword_mode TEXT NOT NULL DEFAULT 'any'")
        if 'name' not in {r[1] for r in c.execute('PRAGMA table_info(patrol_settings)')}:
            c.execute("ALTER TABLE patrol_settings ADD COLUMN name TEXT NOT NULL DEFAULT ''")
        if 'plan_id' not in {r[1] for r in c.execute('PRAGMA table_info(patrol_runs)')}:
            c.execute('ALTER TABLE patrol_runs ADD COLUMN plan_id INTEGER REFERENCES patrol_plans(id)')
            c.execute('ALTER TABLE patrol_runs ADD COLUMN round_number INTEGER')
        if 'delete_requested_at' not in {r[1] for r in c.execute('PRAGMA table_info(patrol_plans)')}:
            c.execute('ALTER TABLE patrol_plans ADD COLUMN delete_requested_at TEXT')
        if 'paused_at' not in {r[1] for r in c.execute('PRAGMA table_info(patrol_plans)')}:
            c.execute('ALTER TABLE patrol_plans ADD COLUMN paused_at TEXT')
        c.execute('CREATE UNIQUE INDEX IF NOT EXISTS idx_patrol_round ON patrol_runs(plan_id,round_number)')
        c.execute('CREATE INDEX IF NOT EXISTS idx_patrol_review_run ON patrol_reviews(run_id,id)')
        review_columns = {row[1] for row in c.execute('PRAGMA table_info(patrol_reviews)')}
        for name, definition in (('progress', "TEXT NOT NULL DEFAULT '{}'"), ('submitted_at', 'TEXT'),
                                 ('finished_at', 'TEXT')):
            if name not in review_columns:
                c.execute(f'ALTER TABLE patrol_reviews ADD COLUMN {name} {definition}')
        c.execute('DROP INDEX IF EXISTS idx_patrol_plan_active')
        backfill_collections = not c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='patrol_plan_events'").fetchone()
        c.execute('''CREATE TABLE IF NOT EXISTS patrol_plan_events (
            plan_id INTEGER NOT NULL REFERENCES patrol_plans(id) ON DELETE CASCADE,
            event_id INTEGER NOT NULL REFERENCES events(id) ON DELETE CASCADE,
            first_run_id INTEGER NOT NULL REFERENCES patrol_runs(id),
            last_run_id INTEGER NOT NULL REFERENCES patrol_runs(id),
            first_seen TEXT NOT NULL, last_seen TEXT NOT NULL, removed_at TEXT,
            PRIMARY KEY(plan_id,event_id)
        )''')
        c.execute('''CREATE INDEX IF NOT EXISTS idx_patrol_plan_events_seen ON patrol_plan_events(plan_id,last_seen DESC,event_id DESC)
                     WHERE removed_at IS NULL''')
        if backfill_collections:
            c.execute('''INSERT INTO patrol_plan_events(plan_id,event_id,first_run_id,last_run_id,first_seen,last_seen)
                SELECT r.plan_id,e.id,min(r.id),max(r.id),min(a.created_at),max(a.created_at)
                FROM patrol_runs r JOIN patrol_reports a ON a.id=r.analysis_id
                JOIN json_each(a.content,'$.candidates') candidate
                JOIN events e ON e.id=json_extract(candidate.value,'$.event_id')
                WHERE r.plan_id IS NOT NULL AND e.deleted_at IS NULL GROUP BY r.plan_id,e.id''')
        backfill_patrol_materials = backfill_collections or not c.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='patrol_plan_materials'"
        ).fetchone()
        c.execute('''CREATE TABLE IF NOT EXISTS patrol_plan_materials (
            plan_id INTEGER NOT NULL, event_id INTEGER NOT NULL,
            document_id INTEGER NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
            PRIMARY KEY(plan_id,event_id,document_id),
            FOREIGN KEY(plan_id,event_id) REFERENCES patrol_plan_events(plan_id,event_id) ON DELETE CASCADE
        )''')
        if backfill_patrol_materials:
            c.execute('''WITH snapshots AS (
                          SELECT r.plan_id,a.content FROM patrol_runs r JOIN patrol_reports a ON a.id=r.analysis_id
                          UNION ALL
                          SELECT r.plan_id,a.content FROM patrol_reviews s JOIN patrol_runs r ON r.id=s.run_id
                          JOIN patrol_reports a ON a.id=s.analysis_id WHERE s.status<>'preview'
                        ), evidence AS (
                          SELECT s.plan_id,m.event_id,item.value document_id FROM snapshots s
                          JOIN json_each(s.content,'$.candidates') candidate
                          JOIN patrol_plan_events m ON m.plan_id=s.plan_id
                           AND m.event_id=json_extract(candidate.value,'$.event_id')
                          JOIN json_each(candidate.value,'$.matched_ids') item
                          UNION
                          SELECT s.plan_id,m.event_id,json_extract(item.value,'$.id') FROM snapshots s
                          JOIN json_each(s.content,'$.candidates') candidate
                          JOIN patrol_plan_events m ON m.plan_id=s.plan_id
                           AND m.event_id=json_extract(candidate.value,'$.event_id')
                          JOIN json_each(candidate.value,'$.evidence') item
                        )
                        INSERT OR IGNORE INTO patrol_plan_materials(plan_id,event_id,document_id)
                        SELECT x.plan_id,x.event_id,d.id FROM evidence x
                        JOIN documents d ON d.id=x.document_id AND d.event_id=x.event_id
                        WHERE d.deleted_at IS NULL''')
        c.executescript("""
            CREATE TABLE IF NOT EXISTS sample_members (
                job_id TEXT NOT NULL REFERENCES crawler_jobs(id), document_id INTEGER NOT NULL REFERENCES documents(id),
                PRIMARY KEY(job_id,document_id)
            );
            CREATE VIEW IF NOT EXISTS visible_events AS SELECT * FROM events WHERE deleted_at IS NULL;
            CREATE VIEW IF NOT EXISTS visible_documents AS SELECT d.* FROM documents d
                JOIN visible_events e ON e.id=d.event_id WHERE d.deleted_at IS NULL;
            CREATE TABLE IF NOT EXISTS intel_flags (
                event_id INTEGER PRIMARY KEY REFERENCES events(id), enabled INTEGER NOT NULL, updated_at TEXT NOT NULL
            );
        """)
        if 'seen_document' not in {r[1] for r in c.execute('PRAGMA table_info(intel_flags)')}:
            c.execute('ALTER TABLE intel_flags ADD COLUMN seen_document INTEGER NOT NULL DEFAULT 0')
        if 'seen_claim' not in {r[1] for r in c.execute('PRAGMA table_info(intel_flags)')}:
            c.execute('ALTER TABLE intel_flags ADD COLUMN seen_claim INTEGER NOT NULL DEFAULT 0')
        if 'archived_at' not in event_columns:
            c.execute('ALTER TABLE events ADD COLUMN archived_at TEXT')
            # An all-archived legacy event becomes one restorable archive entry.
            c.execute("""UPDATE events SET archived_at=? WHERE id IN
                        (SELECT event_id FROM documents GROUP BY event_id HAVING min(archived)=1)""",(now(),))
            c.execute('UPDATE documents SET archived=0 WHERE event_id IN (SELECT id FROM events WHERE archived_at IS NOT NULL)')
            c.execute('DROP VIEW visible_documents')
            c.execute('DROP VIEW visible_events')
            c.execute('CREATE VIEW visible_events AS SELECT * FROM events WHERE deleted_at IS NULL AND archived_at IS NULL')
            c.execute('CREATE VIEW visible_documents AS SELECT d.* FROM documents d JOIN visible_events e ON e.id=d.event_id WHERE d.deleted_at IS NULL AND d.archived=0')
        c.executescript("""
            CREATE VIEW IF NOT EXISTS visible_tasks AS SELECT t.* FROM tasks t
                WHERE (event_id IS NULL OR event_id IN (SELECT id FROM visible_events))
                AND NOT EXISTS (SELECT 1 FROM json_each(t.result,'$.findings') f,json_each(f.value,'$.evidence_ids') i
                                WHERE i.value NOT IN (SELECT id FROM visible_documents));
            CREATE TABLE IF NOT EXISTS display_setting(id INTEGER PRIMARY KEY CHECK(id=1), spec TEXT NOT NULL);
            INSERT OR IGNORE INTO display_setting VALUES(1,'{"preset":"all"}');
            CREATE TABLE IF NOT EXISTS library_version(id INTEGER PRIMARY KEY CHECK(id=1),revision INTEGER NOT NULL);
            INSERT OR IGNORE INTO library_version VALUES(1,0);
            CREATE TABLE IF NOT EXISTS removed_usage(day TEXT PRIMARY KEY, tokens INTEGER NOT NULL);
            CREATE TABLE IF NOT EXISTS situation_agent_daily(day TEXT PRIMARY KEY);
            CREATE TABLE IF NOT EXISTS removed_jobs(day TEXT,platform TEXT,n INTEGER,PRIMARY KEY(day,platform));
            CREATE TABLE IF NOT EXISTS id_watermark(name TEXT PRIMARY KEY, last_id INTEGER NOT NULL);
            CREATE TABLE IF NOT EXISTS capture_cleanup(job TEXT, platform TEXT, fingerprint TEXT, PRIMARY KEY(job,fingerprint));
            CREATE TABLE IF NOT EXISTS suppressed_material(fingerprint TEXT PRIMARY KEY);
            CREATE INDEX IF NOT EXISTS idx_events_first ON events(first_seen);
            CREATE INDEX IF NOT EXISTS idx_tasks_created ON tasks(created_at);
            CREATE INDEX IF NOT EXISTS idx_jobs_created ON crawler_jobs(created_at);
        """)
        c.execute("UPDATE tasks SET status='interrupted', finished_at=?, error='服务重启，任务已中断；可手动重新发起', reserved_tokens=0 WHERE status IN ('queued','running')", (now(),))
        c.execute("UPDATE crawler_jobs SET status='interrupted',finished_at=?,error='后端重启，请重新发起采样' WHERE status IN ('waiting','running')", (now(),))


def next_record_id(c,table):
    # A permanent deletion must not recycle an identifier retained in a historical citation.
    if table not in ('documents','events','patrol_plans','patrol_runs'):
        raise ValueError('unsupported record type')
    current=c.execute(f'SELECT max(id) FROM {table}').fetchone()[0] or 0
    watermark=c.execute('SELECT last_id FROM id_watermark WHERE name=?',(table,)).fetchone()
    return max(current,watermark[0] if watermark else 0)+1


def rows(sql: str, args=()):
    with connection() as c:
        return [dict(r) for r in c.execute(sql, args).fetchall()]


def one(sql: str, args=()):
    result = rows(sql, args)
    return result[0] if result else None


def encode(value):
    return json.dumps(value, ensure_ascii=False)
