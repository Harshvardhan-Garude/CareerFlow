"""Persistent, fail-closed development budget for every paid model provider.

The default path is anchored to the repository, not an application data directory.
Money is stored as integer microdollars. A request is durably reserved before any
network call. Unknown outcomes and orphaned reservations never expire on their
own: they block more paid calls until an operator reconciles billing evidence.
"""
from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timezone
from decimal import Decimal, ROUND_CEILING
import json
from pathlib import Path
import re
import sqlite3
import uuid


HARD_LIMIT_USD = Decimal("3.00")
DEFAULT_OPERATIONAL_LIMIT_USD = Decimal("2.50")
MAX_REQUEST_USD = Decimal("0.05")
MICRO = Decimal(1_000_000)


class BudgetError(RuntimeError):
    pass


class BudgetExceeded(BudgetError):
    pass


class BudgetBlocked(BudgetError):
    pass


class RequestAlreadyAttempted(BudgetError):
    pass


def microdollars(value):
    amount = Decimal(str(value))
    if not amount.is_finite() or amount < 0:
        raise ValueError("Cost must be a finite non-negative amount")
    return int((amount * MICRO).to_integral_value(rounding=ROUND_CEILING))


def dollars(micros):
    return float(Decimal(int(micros)) / MICRO)


def default_ledger_path():
    return Path(__file__).resolve().parents[1] / ".local" / "private" / "llm-budget.sqlite3"


def stamp():
    return datetime.now(timezone.utc).isoformat()


class BudgetLedger:
    def __init__(self, path=None, operational_limit_usd=DEFAULT_OPERATIONAL_LIMIT_USD):
        if path is None:
            legacy = Path(__file__).resolve().parents[1] / ".local" / "llm-budget.sqlite3"
            if legacy.exists():
                old = sqlite3.connect(f"file:{legacy.as_posix()}?mode=ro",uri=True)
                try:
                    has_requests = old.execute("SELECT COUNT(*) FROM requests").fetchone()[0]
                except sqlite3.DatabaseError:
                    raise BudgetBlocked("A legacy budget file cannot be verified; reconcile its state before creating a new ledger") from None
                finally:
                    old.close()
                if has_requests:
                    raise BudgetBlocked("A legacy budget ledger contains attempts; migrate it to the private ledger before further calls")
        self.path = Path(path) if path is not None else default_ledger_path()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        limit = microdollars(operational_limit_usd)
        if not 0 < limit <= microdollars(HARD_LIMIT_USD):
            raise ValueError("Operational budget must be positive and cannot exceed the hard $3 limit")
        with self._db() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS settings (
                  id INTEGER PRIMARY KEY CHECK(id=1), operational_limit INTEGER NOT NULL,
                  hard_limit INTEGER NOT NULL CHECK(hard_limit <= 3000000));
                CREATE TABLE IF NOT EXISTS requests (
                  id TEXT PRIMARY KEY, cache_key TEXT NOT NULL UNIQUE,
                  operation TEXT NOT NULL, provider TEXT NOT NULL, model TEXT NOT NULL,
                  state TEXT NOT NULL, reserved INTEGER NOT NULL, accounted INTEGER NOT NULL DEFAULT 0,
                  input_bound INTEGER NOT NULL, output_cap INTEGER NOT NULL,
                  input_tokens INTEGER, output_tokens INTEGER, provider_request_id TEXT,
                  error_type TEXT, created_at TEXT NOT NULL, settled_at TEXT,
                  evidence_reference TEXT);
                CREATE TABLE IF NOT EXISTS result_cache (
                  cache_key TEXT PRIMARY KEY, request_id TEXT NOT NULL, result_json TEXT NOT NULL);
            """)
            db.execute("BEGIN IMMEDIATE")
            db.execute("INSERT OR IGNORE INTO settings VALUES(1,?,?)", (limit, microdollars(HARD_LIMIT_USD)))
            # A different data directory/process cannot silently increase a budget.
            db.execute("UPDATE settings SET operational_limit=MIN(operational_limit,?), hard_limit=MIN(hard_limit,3000000) WHERE id=1", (limit,))

    @contextmanager
    def _db(self):
        db = sqlite3.connect(self.path, timeout=30)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA busy_timeout=30000")
        db.execute("PRAGMA journal_mode=WAL")
        try:
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    @staticmethod
    def _totals(db):
        row = db.execute("""SELECT COALESCE(SUM(accounted),0) spent,
             COALESCE(SUM(CASE WHEN state IN ('RESERVED','UNKNOWN') THEN reserved ELSE 0 END),0) outstanding,
             COALESCE(SUM(CASE WHEN state IN ('RESERVED','UNKNOWN') THEN 1 ELSE 0 END),0) unresolved,
             COUNT(*) attempts FROM requests""").fetchone()
        limits = db.execute("SELECT * FROM settings WHERE id=1").fetchone()
        return {"spent": row["spent"], "outstanding": row["outstanding"], "unresolved": row["unresolved"],
                "attempts": row["attempts"], "operational_limit": limits["operational_limit"], "hard_limit": limits["hard_limit"]}

    def status(self):
        with self._db() as db:
            total = self._totals(db)
            unresolved = [dict(row) for row in db.execute("""SELECT id,operation,provider,model,state,created_at,error_type
                        FROM requests WHERE state IN ('RESERVED','UNKNOWN') ORDER BY created_at""")]
        committed = total["spent"] + total["outstanding"]
        return {"operational_limit_usd": dollars(total["operational_limit"]), "hard_limit_usd": dollars(total["hard_limit"]),
                "accounted_spend_usd": dollars(total["spent"]), "outstanding_reserved_usd": dollars(total["outstanding"]),
                "committed_ceiling_usd": dollars(committed),
                "remaining_usd": dollars(max(0, min(total["operational_limit"],total["hard_limit"]) - committed)),
                "paid_calls_blocked": bool(total["unresolved"] or committed >= min(total["operational_limit"],total["hard_limit"])),
                "unresolved_requests": unresolved, "attempt_count": total["attempts"],
                "scope": "repository-wide development budget; independent of application data directory",
                "cost_basis": "Conservative published/configured token rates; provider billing remains authoritative"}

    def cached(self, cache_key):
        with self._db() as db:
            row = db.execute("SELECT result_json FROM result_cache WHERE cache_key=?", (cache_key,)).fetchone()
        return json.loads(row[0]) if row else None

    def reserve(self, cache_key, *, operation, provider, model, amount_usd, input_bound, output_cap):
        if not re.fullmatch(r"[0-9a-f]{64}", cache_key):
            raise ValueError("Cache keys must be SHA-256 digests, never raw prompts")
        amount = microdollars(amount_usd)
        if amount <= 0 or amount > microdollars(MAX_REQUEST_USD):
            raise BudgetExceeded("The request exceeds the conservative per-request cost ceiling")
        if not isinstance(input_bound, int) or not isinstance(output_cap, int) or input_bound <= 0 or output_cap <= 0:
            raise ValueError("Token bounds must be positive integers")
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            cached = db.execute("SELECT result_json FROM result_cache WHERE cache_key=?", (cache_key,)).fetchone()
            if cached:
                return {"cached": json.loads(cached[0])}
            prior = db.execute("SELECT id,state FROM requests WHERE cache_key=?", (cache_key,)).fetchone()
            if prior:
                raise RequestAlreadyAttempted("This exact request was already attempted; unresolved or invalid calls are never automatically repeated")
            total = self._totals(db)
            if total["unresolved"]:
                raise BudgetBlocked("A paid call is active or has an unknown outcome; reconcile it before any further paid call")
            if total["spent"] + total["outstanding"] + amount > min(total["operational_limit"],total["hard_limit"]):
                raise BudgetExceeded("Paid call would exceed the operational budget or hard $3 ceiling")
            identity = uuid.uuid4().hex
            db.execute("""INSERT INTO requests(id,cache_key,operation,provider,model,state,reserved,input_bound,output_cap,created_at)
                          VALUES(?,?,?,?,?,'RESERVED',?,?,?,?)""",
                       (identity,cache_key,operation,provider,model,amount,input_bound,output_cap,stamp()))
        return {"request_id": identity, "reserved_usd": dollars(amount)}

    def unknown(self, request_id, error_type, provider_request_id=None):
        # Never persist exception messages or HTTP bodies, which may contain input.
        safe_type = re.sub(r"[^A-Za-z0-9_]", "", str(error_type))[:80] or "UnknownFailure"
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("UPDATE requests SET state='UNKNOWN',error_type=?,provider_request_id=COALESCE(?,provider_request_id) WHERE id=? AND state IN ('RESERVED','UNKNOWN')",
                       (safe_type,provider_request_id,request_id))

    def settle(self, request_id, *, cost_usd, input_tokens, output_tokens, provider_request_id=None, result=None, invalid=False, error_type=None):
        if error_type not in {None, "OutputLength", "Refusal", "IncompleteOutput", "SchemaValidation", "EvidenceValidation", "UnknownEvidence", "DeterministicConstraint"}:
            raise ValueError("Validation diagnostics must use a fixed content-free error code")
        cost = microdollars(cost_usd)
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM requests WHERE id=?", (request_id,)).fetchone()
            if not row:
                raise ValueError("Unknown budget reservation")
            if row["state"] not in {"RESERVED", "UNKNOWN"}:
                raise ValueError("Budget reservation was already settled")
            if cost > row["reserved"] or input_tokens > row["input_bound"] or output_tokens > row["output_cap"]:
                raise BudgetBlocked("Reported usage exceeded the conservative reservation; retain the reservation for manual reconciliation")
            if min(input_tokens,output_tokens) < 0:
                raise ValueError("Token usage cannot be negative")
            state = "INVALID" if invalid else "SETTLED"
            db.execute("""UPDATE requests SET state=?,accounted=?,input_tokens=?,output_tokens=?,provider_request_id=?,settled_at=?,error_type=? WHERE id=?""",
                       (state,cost,input_tokens,output_tokens,provider_request_id,stamp(),error_type if invalid else None,request_id))
            if result is not None and not invalid:
                db.execute("INSERT INTO result_cache VALUES(?,?,?)", (row["cache_key"],request_id,json.dumps(result,sort_keys=True,separators=(",",":"))))

    def reconcile(self, request_id, *, confirmed_cost_usd, evidence_reference):
        """Explicit operator action after checking provider billing; no API retry.

        There is deliberately no automatic zero-cost release or timeout expiry.
        A reconciled request has no generated-result cache and cannot be repeated
        under the same input hash. The evidence reference is an opaque billing
        record ID, not a request body, token, or free-form message.
        """
        if not isinstance(evidence_reference,str) or not re.fullmatch(r"[A-Za-z0-9_.:-]{3,160}",evidence_reference):
            raise ValueError("Use an opaque billing-evidence identifier, never content or credentials")
        cost = microdollars(confirmed_cost_usd)
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            row=db.execute("SELECT * FROM requests WHERE id=?",(request_id,)).fetchone()
            if not row or row["state"] not in {"RESERVED","UNKNOWN"}:
                raise ValueError("Only unresolved paid calls require billing reconciliation")
            if cost > row["reserved"]:
                raise BudgetBlocked("Confirmed cost exceeds its reservation; paid calls remain blocked for operator investigation")
            db.execute("UPDATE requests SET state='RECONCILED',accounted=?,settled_at=?,evidence_reference=? WHERE id=?",
                       (cost,stamp(),evidence_reference,request_id))
        return self.status()

    def attempts(self):
        """Safe usage metadata; this deliberately excludes cache/output contents."""
        with self._db() as db:
            rows=db.execute("""SELECT id,operation,provider,model,state,reserved,accounted,input_bound,output_cap,
                input_tokens,output_tokens,provider_request_id,error_type,created_at,settled_at FROM requests ORDER BY created_at""")
            result=[]
            for row in rows:
                item=dict(row)
                item["reserved_usd"],item["accounted_cost_usd"]=dollars(item.pop("reserved")),dollars(item.pop("accounted"))
                result.append(item)
        return result
