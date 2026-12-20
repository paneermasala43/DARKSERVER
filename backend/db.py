import sqlite3, uuid
from contextlib import contextmanager
from datetime import date
from pathlib import Path

DB = Path("/app/data/darkserver.db")
DB.parent.mkdir(parents=True, exist_ok=True)

@contextmanager
def conn():
    c = sqlite3.connect(DB)
    c.row_factory = sqlite3.Row
    try:
        yield c
        c.commit()
    finally:
        c.close()

def init():
    with conn() as c:
        c.executescript("""
        CREATE TABLE IF NOT EXISTS jobs (
            id TEXT PRIMARY KEY,
            source_type TEXT,
            source_url TEXT,
            title TEXT,
            audio_path TEXT,
            video_path TEXT,
            status TEXT DEFAULT 'pending',
            error TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );
        CREATE TABLE IF NOT EXISTS settings (k TEXT PRIMARY KEY, v TEXT);
        CREATE TABLE IF NOT EXISTS daily (day TEXT PRIMARY KEY, n INTEGER DEFAULT 0);
        INSERT OR IGNORE INTO settings VALUES ('daily_limit','2');
        """)

def get_limit():
    with conn() as c:
        r = c.execute("SELECT v FROM settings WHERE k='daily_limit'").fetchone()
        return int(r["v"]) if r else 2

def set_limit(n):
    n = max(1, min(50, int(n)))
    with conn() as c:
        c.execute("INSERT INTO settings VALUES('daily_limit',?) ON CONFLICT(k) DO UPDATE SET v=excluded.v", (str(n),))

def today_count():
    d = date.today().isoformat()
    with conn() as c:
        r = c.execute("SELECT n FROM daily WHERE day=?", (d,)).fetchone()
        return r["n"] if r else 0

def bump_today():
    d = date.today().isoformat()
    with conn() as c:
        c.execute("INSERT INTO daily(day,n) VALUES(?,1) ON CONFLICT(day) DO UPDATE SET n=n+1", (d,))

def add_job(source_type, url, title):
    jid = uuid.uuid4().hex[:12]
    with conn() as c:
        c.execute("INSERT INTO jobs(id,source_type,source_url,title) VALUES(?,?,?,?)", (jid, source_type, url, title))
    return jid

def update_job(jid, **kw):
    if not kw: return
    cols = ",".join(f"{k}=?" for k in kw)
    with conn() as c:
        c.execute(f"UPDATE jobs SET {cols} WHERE id=?", (*kw.values(), jid))

def list_jobs():
    with conn() as c:
        rows = c.execute("SELECT * FROM jobs ORDER BY created_at DESC LIMIT 100").fetchall()
        return [dict(r) for r in rows]

def get_job(jid):
    with conn() as c:
        r = c.execute("SELECT * FROM jobs WHERE id=?", (jid,)).fetchone()
        return dict(r) if r else None
