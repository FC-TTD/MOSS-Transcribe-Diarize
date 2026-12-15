"""Durable dispatch for the single SCR service. Never persist browser cookies or file paths."""
from contextlib import closing
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
import json
import sqlite3
import threading
import time
import uuid

from fastapi import HTTPException


class Dispatch:
    def __init__(self, path, run):
        self.path, self.run = Path(path), run
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="scr-import")
        self.guard = threading.Lock()
        self.running = False

    def connect(self):
        db = sqlite3.connect(self.path, timeout=8)
        db.row_factory = sqlite3.Row
        db.executescript("""
          CREATE TABLE IF NOT EXISTS queue(
            ticket TEXT PRIMARY KEY, project TEXT NOT NULL, author TEXT NOT NULL,
            payload TEXT NOT NULL, state TEXT NOT NULL, message TEXT DEFAULT '',
            priority INTEGER DEFAULT 0, attempts INTEGER DEFAULT 0, created REAL NOT NULL);
          CREATE UNIQUE INDEX IF NOT EXISTS active_project ON queue(project)
            WHERE state IN ('waiting','reading','committing');
          CREATE INDEX IF NOT EXISTS entries ON queue(author,project,created);
        """)
        return db

    def enqueue(self, author, items):
        tickets = []
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            for row in items:
                pid = row["project"]
                data = json.dumps(row, sort_keys=True)
                current = db.execute("SELECT * FROM queue WHERE project=? AND state IN ('waiting','reading','committing')", (pid,)).fetchone()
                if current:
                    same = current['author']==author and current['payload']==data
                    tickets.append(dict(project=pid, state='existing' if same else 'busy'))
                    continue
                db.execute("INSERT INTO queue(ticket,project,author,payload,state,created) VALUES (?,?,?,?,'waiting',?)",
                           (uuid.uuid4().hex,pid,author,data,time.time()))
                tickets.append(dict(project=pid,state='waiting'))
        self.wake()
        return tickets

    def status(self, author, project=None):
        if not self.path.exists():
            return {}
        with closing(self.connect()) as db:
            sql = "SELECT ticket,project,state,message,created FROM queue WHERE author=?"
            params = [author]
            if project:
                sql += " AND project=?"
                params.append(project)
            rows = db.execute(sql+" ORDER BY rowid",params)
            return {r['project']:dict(r) for r in rows}

    def control(self, author, project, ticket, action):
        if action not in ('cancel','first'):
            raise HTTPException(422,'请选择取消或优先处理')
        with closing(self.connect()) as db, db:
            change = "state='cancelled'" if action=='cancel' else "priority=1"
            allowed = "('waiting','reading')" if action=='cancel' else "('waiting')"
            result = db.execute(f"UPDATE queue SET {change} WHERE ticket=? AND project=? AND author=? AND state IN {allowed}",
                                (ticket,project,author))
            if not result.rowcount:
                raise HTTPException(409,'该集已开始保存或处理，请刷新查看进度')
        return {'ok':True}

    def recover(self):
        if not self.path.exists():
            return
        with closing(self.connect()) as db, db:
            db.execute("UPDATE queue SET state='waiting' WHERE state IN ('reading','committing')")
        self.wake()

    def wake(self):
        with self.guard:
            if not self.running:
                self.running=True
                self.pool.submit(self.drain)

    def drain(self):
        try:
            while self.step():
                pass
        finally:
            with self.guard:
                self.running=False
            with closing(self.connect()) as db:
                if db.execute("SELECT 1 FROM queue WHERE state='waiting'").fetchone():
                    self.wake()

    def step(self):
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            row=db.execute("SELECT * FROM queue WHERE state='waiting' ORDER BY priority DESC,rowid LIMIT 1").fetchone()
            if not row:
                return False
            ticket=row['ticket']
            db.execute("UPDATE queue SET state='reading',attempts=attempts+1 WHERE ticket=?", (ticket,))
        last=0
        def check(commit=False):
            nonlocal last
            now=time.monotonic()
            if not commit and now-last<0.25:return
            last=now
            with closing(self.connect()) as db, db:
                if commit:
                    changed=db.execute("UPDATE queue SET state='committing' WHERE ticket=? AND state='reading'",(ticket,)).rowcount
                else:
                    changed=db.execute("SELECT 1 FROM queue WHERE ticket=? AND state='reading'",(ticket,)).fetchone()
                if not changed:
                    raise HTTPException(409,'已取消')
        state,message='sent',''
        try:
            self.run(row['author'],json.loads(row['payload']),check)
        except (HTTPException,OSError) as error:
            retry=isinstance(error,OSError) or error.status_code in (429,502,503,504)
            state='waiting' if retry and row['attempts']<2 else 'failed'
            message='暂时无法读取素材，请检查连接后重试' if retry else str(error.detail)[:140]
        except Exception:
            state,message='failed','该集未能提交，请核对台本和片源后重试'
        with closing(self.connect()) as db, db:
            db.execute("UPDATE queue SET state=?,message=? WHERE ticket=? AND state!='cancelled'",(state,message,ticket))
        if state=='waiting':
            time.sleep(1+row['attempts'])
        return True
