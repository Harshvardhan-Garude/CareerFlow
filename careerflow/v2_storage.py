"""Private V2 artifacts and transactional records; never a workflow payload store.

All values are local. Only randomly generated artifact references cross the
workflow boundary. V1 databases and the global LLM budget are deliberately not
opened or relocated here.
"""
from __future__ import annotations

from contextlib import contextmanager
import json
from pathlib import Path
import sqlite3
import uuid

from .storage import ClosingConnection, dumps


DEFAULT_DIRECTORY = Path(__file__).resolve().parents[1] / ".local" / "private" / "v2"


class V2Store:
    def __init__(self, directory=None):
        self.directory = Path(directory) if directory else DEFAULT_DIRECTORY
        self.directory.mkdir(parents=True, exist_ok=True)
        self.path = self.directory / "v2.sqlite3"
        with self.connect() as db:
            db.executescript("""
                PRAGMA journal_mode=WAL;
                CREATE TABLE IF NOT EXISTS records(
                    kind TEXT NOT NULL,id TEXT NOT NULL,data TEXT NOT NULL,
                    PRIMARY KEY(kind,id));
                CREATE TABLE IF NOT EXISTS job_keys(key TEXT PRIMARY KEY,job_id TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS run_keys(key TEXT PRIMARY KEY,run_id TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS artifacts(
                    ref TEXT PRIMARY KEY,run_id TEXT NOT NULL,stage TEXT NOT NULL,
                    input_hash TEXT NOT NULL,data TEXT NOT NULL,
                    UNIQUE(run_id,stage,input_hash));
                CREATE TABLE IF NOT EXISTS audit(
                    seq INTEGER PRIMARY KEY AUTOINCREMENT,run_id TEXT NOT NULL,
                    at TEXT NOT NULL,event TEXT NOT NULL,data TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS mail_events(
                    event_id TEXT PRIMARY KEY,run_id TEXT,data TEXT NOT NULL);
            """)

    def connect(self):
        db = sqlite3.connect(self.path, timeout=30, factory=ClosingConnection)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA busy_timeout=30000")
        return db

    @contextmanager
    def transaction(self):
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            yield db

    @staticmethod
    def get(db, kind, identity, default=None):
        row = db.execute("SELECT data FROM records WHERE kind=? AND id=?", (kind, identity)).fetchone()
        return json.loads(row[0]) if row else default

    @staticmethod
    def put(db, kind, identity, data):
        db.execute("INSERT INTO records VALUES(?,?,?) ON CONFLICT(kind,id) DO UPDATE SET data=excluded.data",
                   (kind, identity, dumps(data)))

    @staticmethod
    def all(db, kind):
        return [json.loads(row[0]) for row in db.execute("SELECT data FROM records WHERE kind=? ORDER BY id", (kind,))]

    @staticmethod
    def artifact(db, run_id, stage, input_hash, data):
        row = db.execute("SELECT ref FROM artifacts WHERE run_id=? AND stage=? AND input_hash=?",
                         (run_id, stage, input_hash)).fetchone()
        if row:
            return row[0]
        ref = "v2-" + uuid.uuid4().hex
        db.execute("INSERT INTO artifacts VALUES(?,?,?,?,?)", (ref, run_id, stage, input_hash, dumps(data)))
        return ref

    @staticmethod
    def read_artifact(db, ref):
        row = db.execute("SELECT data FROM artifacts WHERE ref=?", (ref,)).fetchone()
        if not row:
            raise ValueError("Unknown local artifact reference")
        return json.loads(row[0])

    @staticmethod
    def cached(db, run_id, stage, input_hash):
        row = db.execute("SELECT ref,data FROM artifacts WHERE run_id=? AND stage=? AND input_hash=?",
                         (run_id, stage, input_hash)).fetchone()
        return {"ref": row[0], "data": json.loads(row[1])} if row else None
