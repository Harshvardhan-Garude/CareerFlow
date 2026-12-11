"""SQLite source of truth and an independently committed sandbox portal.

Transactions use BEGIN IMMEDIATE so all workers agree about scarce slots. The
portal deliberately has its own database: an accepted receipt survives a worker
failure before CareerFlow records completion.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
from contextlib import contextmanager
from pathlib import Path


def dumps(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def digest(value):
    return hashlib.sha256(dumps(value).encode()).hexdigest()


class ClosingConnection(sqlite3.Connection):
    """SQLite's built-in context manager does not close file handles."""
    def __exit__(self, exc_type, exc_value, traceback):
        try:
            return super().__exit__(exc_type, exc_value, traceback)
        finally:
            self.close()


class Store:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as db:
            db.executescript("""
                PRAGMA journal_mode=WAL;
                CREATE TABLE IF NOT EXISTS entities(
                    kind TEXT NOT NULL, id TEXT NOT NULL, data TEXT NOT NULL,
                    PRIMARY KEY(kind,id));
                CREATE TABLE IF NOT EXISTS applications(
                    id TEXT PRIMARY KEY, candidate_id TEXT NOT NULL,
                    job_id TEXT NOT NULL, company_id TEXT NOT NULL,
                    requisition_id TEXT NOT NULL, data TEXT NOT NULL,
                    UNIQUE(candidate_id,job_id));
                CREATE TABLE IF NOT EXISTS history(
                    id TEXT PRIMARY KEY, candidate_id TEXT NOT NULL,
                    company_id TEXT NOT NULL, requisition_id TEXT NOT NULL,
                    applied_at TEXT NOT NULL, data TEXT NOT NULL);
                CREATE INDEX IF NOT EXISTS history_company ON history(candidate_id,company_id);
                CREATE TABLE IF NOT EXISTS reservations(
                    application_id TEXT PRIMARY KEY, candidate_id TEXT NOT NULL,
                    company_id TEXT NOT NULL, requisition_id TEXT NOT NULL,
                    created_at TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS audit(
                    seq INTEGER PRIMARY KEY AUTOINCREMENT, application_id TEXT,
                    at TEXT NOT NULL, event TEXT NOT NULL, details TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS interactions(
                    id TEXT PRIMARY KEY, application_id TEXT NOT NULL,
                    at TEXT NOT NULL, data TEXT NOT NULL);
            """)

    def connect(self):
        db = sqlite3.connect(self.path, timeout=30, factory=ClosingConnection)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA busy_timeout=30000")
        return db

    @contextmanager
    def transaction(self):
        db = self.connect()
        try:
            db.execute("BEGIN IMMEDIATE")
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    @staticmethod
    def get(db, kind, identity, default=None):
        row = db.execute("SELECT data FROM entities WHERE kind=? AND id=?", (kind, identity)).fetchone()
        return json.loads(row[0]) if row else default

    @staticmethod
    def put(db, kind, identity, data):
        db.execute("INSERT INTO entities VALUES(?,?,?) ON CONFLICT(kind,id) DO UPDATE SET data=excluded.data",
                   (kind, identity, dumps(data)))

    @staticmethod
    def all(db, kind):
        return [json.loads(r[0]) for r in db.execute("SELECT data FROM entities WHERE kind=? ORDER BY id", (kind,))]

    @staticmethod
    def application(db, identity):
        row = db.execute("SELECT data FROM applications WHERE id=?", (identity,)).fetchone()
        if not row:
            raise ValueError("Application not found")
        return json.loads(row[0])

    @staticmethod
    def put_application(db, app):
        db.execute("""INSERT INTO applications VALUES(?,?,?,?,?,?) ON CONFLICT(id)
            DO UPDATE SET data=excluded.data""", (app["id"], app["candidate_id"], app["job_id"],
            app["company_id"], app["requisition_id"], dumps(app)))

    @staticmethod
    def applications(db):
        return [json.loads(r[0]) for r in db.execute("SELECT data FROM applications ORDER BY id")]


class SandboxPortal:
    """No networking or real application submission. Receipts are the side effect."""
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as db:
            db.executescript("""
                PRAGMA journal_mode=WAL;
                CREATE TABLE IF NOT EXISTS receipts(
                    idempotency_key TEXT PRIMARY KEY, payload_hash TEXT NOT NULL,
                    receipt TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS crash_markers(
                    idempotency_key TEXT PRIMARY KEY);
            """)

    def connect(self):
        db = sqlite3.connect(self.path, timeout=30, factory=ClosingConnection)
        db.execute("PRAGMA busy_timeout=30000")
        return db

    def lookup(self, key):
        with self.connect() as db:
            row = db.execute("SELECT receipt FROM receipts WHERE idempotency_key=?", (key,)).fetchone()
        return json.loads(row[0]) if row else None

    def submit(self, key, payload, now):
        payload_hash = digest(payload)
        receipt = {"id": "sandbox-" + hashlib.sha256(key.encode()).hexdigest()[:20],
                   "idempotency_key": key, "accepted_at": now, "mode": "SANDBOX",
                   "payload_hash": payload_hash, "job_id": payload["job_id"],
                   "candidate_id": payload["candidate_id"], "application_id": payload["application_id"]}
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT payload_hash,receipt FROM receipts WHERE idempotency_key=?", (key,)).fetchone()
            if row:
                if row[0] != payload_hash:
                    raise ValueError("Idempotency key was already used with different application content")
                return json.loads(row[1])
            db.execute("INSERT INTO receipts VALUES(?,?,?)", (key, payload_hash, dumps(receipt)))
        return receipt

    def claim_crash(self, key):
        with self.connect() as db:
            cursor = db.execute("INSERT OR IGNORE INTO crash_markers VALUES(?)", (key,))
        return cursor.rowcount == 1

    def count(self, key=None):
        with self.connect() as db:
            if key is None:
                return db.execute("SELECT COUNT(*) FROM receipts").fetchone()[0]
            return db.execute("SELECT COUNT(*) FROM receipts WHERE idempotency_key=?", (key,)).fetchone()[0]

    def receipts(self):
        with self.connect() as db:
            return [json.loads(row[0]) for row in db.execute("SELECT receipt FROM receipts ORDER BY idempotency_key")]
