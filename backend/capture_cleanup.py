"""Clean application-owned sampling output after a confirmed database transaction."""
import hashlib
import json
import os
import re
import threading

from . import config
from .db import connection, rows

_lock=threading.Lock()


def queue(c,kind):
    if kind=='jobs':
        c.execute("""INSERT OR IGNORE INTO capture_cleanup(job,platform,fingerprint)
                     SELECT id,platform,'*' FROM crawler_jobs WHERE id IN picked""")
    else:
        c.execute("""INSERT OR IGNORE INTO capture_cleanup(job,platform,fingerprint)
                     SELECT j.id,j.platform,d.fingerprint FROM documents d JOIN sample_members m ON d.id=m.document_id
                     JOIN crawler_jobs j ON j.id=m.job_id WHERE d.id IN doc""")


def clean(job,platform,hashes):
    from .collectors import normalize_record
    from .pipeline import canonical_url
    if not re.fullmatch(r'[a-f0-9]{16}',job):
        raise ValueError('unexpected job directory')
    root=config.DB_PATH.parent.resolve()/'crawler'
    if root.resolve()!=root:raise ValueError('unexpected capture root')
    folder=root/job
    if not folder.exists():return
    if folder.resolve()!=folder or folder.is_symlink() or getattr(folder,'is_junction',lambda:False)():
        raise ValueError('unexpected job directory')
    for path in folder.rglob('*'):
        if not path.is_file() or path.is_symlink() or not path.resolve().is_relative_to(folder):continue
        if '*' in hashes:
            path.unlink()
            continue
        if path.suffix not in ('.json','.jsonl') or path.name=='status.json':continue
        text=path.read_text(encoding='utf-8-sig')
        labels=[json.loads(line) for line in text.splitlines() if line.strip()] if path.suffix=='.jsonl' else json.loads(text)
        if not isinstance(labels,list):continue
        kept=[]
        for record in labels:
            item=normalize_record(platform,record) if isinstance(record,dict) else None
            key=hashlib.sha256((canonical_url(item.url)+'|'+item.title.strip()).encode()).hexdigest() if item else None
            if key not in hashes:kept.append(record)
        if len(kept)!=len(labels):
            data='\n'.join(json.dumps(r,ensure_ascii=False) for r in kept) if path.suffix=='.jsonl' else json.dumps(kept,ensure_ascii=False)
            temp=path.with_suffix(path.suffix+'.cleaning')
            temp.write_text(data,encoding='utf-8')
            os.replace(temp,path)


def drain():
    if not _lock.acquire(blocking=False):return
    try:
        jobs={}
        for r in rows('SELECT * FROM capture_cleanup'):
            jobs.setdefault((r['job'],r['platform']),[]).append(r['fingerprint'])
        for (job,platform),hashes in jobs.items():
            try:clean(job,platform,set(hashes))
            except (OSError,ValueError):continue
            with connection() as c:
                c.executemany('DELETE FROM capture_cleanup WHERE job=? AND fingerprint=?',[(job,key) for key in hashes])
    finally:_lock.release()

