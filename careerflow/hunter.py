"""Bounded Hunter account/finder client; addresses and ledger are local only.

Official reference: https://hunter.io/api-documentation/v2
No campaigns, sending, Domain Search, or second verification request exists.
"""
from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import time
from urllib.parse import urlsplit
from uuid import uuid4

import httpx

API_ROOT = "https://api.hunter.io/v2"
DEFAULT_DIRECTORY = Path(__file__).resolve().parents[1] / ".local/private/hunter"


class HunterBlocked(ValueError):
    """Fixed codes only: never expose provider payloads, names or addresses."""


def _now():
    return datetime.now(timezone.utc)


def _date(value):
    try:
        result = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return result if result.tzinfo else result.replace(tzinfo=timezone.utc)
    except (ValueError, TypeError):
        return None


def _amount(value):
    try:
        number = Decimal(str(value))
        if not number.is_finite() or number < 0:
            raise ValueError
        return float(number)
    except (InvalidOperation, ValueError, TypeError):
        raise HunterBlocked("HUNTER_INVALID_CREDIT_ACCOUNTING") from None


def _hash(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def account_metadata(data):
    """Return only plan/quota metadata. Never retain account identity fields."""
    requests = data.get("requests")
    if not isinstance(requests, dict):
        raise HunterBlocked("HUNTER_QUOTA_UNAVAILABLE")
    unit, key = ("credit", "credits") if "credits" in requests else ("search", "searches")
    quotas = {}
    for name in ("credits", "searches", "verifications"):
        value = requests.get(name)
        if isinstance(value, dict):
            # A provider's explicit remaining balance is authoritative; total
            # available is never treated as the unused balance.
            if "remaining" not in value:
                raise HunterBlocked("HUNTER_QUOTA_UNAVAILABLE")
            quotas[name] = {field: _amount(value[field]) for field in ("used", "available", "remaining") if field in value}
    if key not in quotas:
        raise HunterBlocked("HUNTER_QUOTA_UNAVAILABLE")
    return {"authentication": "VERIFIED", "plan_name": str(data.get("plan_name", "UNKNOWN"))[:80],
            "plan_level": data.get("plan_level"), "reset_date": data.get("reset_date"),
            "quota_mode": "SHARED_POOL" if unit == "credit" else "SEPARATE_QUOTAS",
            "unit": unit, "provider_remaining": quotas[key]["remaining"], "requests": quotas,
            "account_endpoint_cost": 0, "overages_enabled_by_careerflow": False}


class HunterProvider:
    def __init__(self, api_key=None, data_dir=None, *, transport=None, clock=None,
                 max_lookups=3, per_run_limit=3, min_interval_seconds=1.0, sleeper=None):
        if type(max_lookups) is not int or not 1 <= max_lookups <= 5 or type(per_run_limit) is not int or not 1 <= per_run_limit <= max_lookups:
            raise ValueError("Hunter lookup limits must be between one and five")
        self._api_key = api_key if api_key is not None else os.getenv("HUNTER_API_KEY", "")
        self.directory = Path(data_dir or DEFAULT_DIRECTORY)
        self.directory.mkdir(parents=True, exist_ok=True)
        self.path = self.directory / "hunter.sqlite3"
        self.clock, self.sleep = clock or _now, sleeper or time.sleep
        self.interval = max(0.0, min(float(min_interval_seconds), 5.0))
        self.transport = transport
        with self._db() as db:
            db.executescript("""
            CREATE TABLE IF NOT EXISTS control(id INTEGER PRIMARY KEY, data TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS requests(id TEXT PRIMARY KEY, cache_key TEXT NOT NULL,
              run_id TEXT NOT NULL, state TEXT NOT NULL, reserved REAL NOT NULL,
              used REAL, unit TEXT, created_at TEXT NOT NULL, settled_at TEXT,
              result TEXT, error_code TEXT, request_id TEXT);
            CREATE INDEX IF NOT EXISTS request_cache ON requests(cache_key,state);
            """)
            db.execute("INSERT OR IGNORE INTO control VALUES(1,?)", (json.dumps({"max_lookups": max_lookups,
                        "per_run_limit": per_run_limit, "account": None, "next_request_at": None}),))

    @contextmanager
    def _db(self):
        db = sqlite3.connect(self.path, timeout=30)
        db.row_factory = sqlite3.Row
        try:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("BEGIN IMMEDIATE")
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    @staticmethod
    def _control(db):
        return json.loads(db.execute("SELECT data FROM control WHERE id=1").fetchone()[0])

    @staticmethod
    def _save(db, value):
        db.execute("UPDATE control SET data=? WHERE id=1", (json.dumps(value),))

    def _get(self, endpoint, params=None):
        if not self._api_key:
            raise HunterBlocked("HUNTER_AUTHORIZATION_REQUIRED")
        # Credentials never enter URLs, exception strings, stored requests or logs.
        with httpx.Client(transport=self.transport, timeout=25, follow_redirects=False) as client:
            return client.get(API_ROOT + endpoint, params=params, headers={"X-API-KEY": self._api_key})

    def check_account(self):
        """Free check; serialize it with reservations across worker processes."""
        with self._db() as db:
            control = self._control(db)
            for attempt in range(2):
                try:
                    response = self._get("/account")
                    if response.status_code in {429, 500, 502, 503, 504} and attempt == 0:
                        self.sleep(1)
                        continue
                    if response.status_code != 200:
                        raise HunterBlocked({401: "HUNTER_AUTHORIZATION_REQUIRED", 403: "HUNTER_ACCESS_DENIED",
                                             429: "HUNTER_RATE_LIMITED"}.get(response.status_code, "HUNTER_ACCOUNT_UNAVAILABLE"))
                    account = account_metadata(response.json()["data"])
                    break
                except HunterBlocked:
                    raise
                except (httpx.HTTPError, ValueError, KeyError, TypeError):
                    if attempt == 0:
                        self.sleep(1)
                    else:
                        raise HunterBlocked("HUNTER_ACCOUNT_UNAVAILABLE") from None
            previous = control.get("account")
            same_period = bool(previous and previous.get("reset_date") == account.get("reset_date") and previous.get("unit") == account["unit"])
            account["safe_remaining"] = min(account["provider_remaining"], previous["safe_remaining"]) if same_period else account["provider_remaining"]
            account["checked_at"] = self.clock().isoformat()
            control["account"] = account
            self._save(db, control)
        return account

    def status(self):
        with self._db() as db:
            control = self._control(db)
            rows = db.execute("SELECT state,unit,used,reserved FROM requests").fetchall()
        return {"configured": bool(self._api_key), "account": control["account"],
                "max_lookups": control["max_lookups"], "per_run_limit": control["per_run_limit"],
                "lookup_attempts": len(rows), "completed": sum(r["state"] == "COMPLETE" for r in rows),
                "unknown_or_pending": sum(r["state"] in {"RESERVED", "UNKNOWN"} for r in rows),
                "actual_used_by_unit": {u: sum(r["used"] or 0 for r in rows if r["unit"] == u) for u in ("credit", "search", "verification")},
                "outstanding_reserved": sum(r["reserved"] for r in rows if r["state"] in {"RESERVED", "UNKNOWN"}),
                "sending_supported": False, "professional_addresses": "PRIVATE_LOCAL_ONLY"}

    def _contact(self, contact):
        name, domain = contact.get("name"), str(contact.get("employer_domain", "")).lower()
        date = _date(contact.get("checked_at"))
        url = urlsplit(str(contact.get("source_url", "")))
        if (not isinstance(name, str) or not 3 <= len(name) <= 120 or len(name.split()) < 2
                or any(ord(c) < 32 for c in name) or "@" in name
                or not re.fullmatch(r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}", domain)
                or domain in {"gmail.com", "yahoo.com", "outlook.com", "hotmail.com", "icloud.com", "proton.me"}
                or contact.get("current_employer_verified") is not True
                or contact.get("relevance") not in {"TEAM", "ENGINEERING", "RECRUITING"}
                or date is None or not self.clock() - timedelta(days=30) <= date <= self.clock() + timedelta(minutes=5)
                or url.scheme != "https" or not url.hostname or url.username or url.password):
            raise HunterBlocked("HUNTER_VERIFIED_RELEVANT_PROFESSIONAL_REQUIRED")
        return {"full_name": name.strip(), "domain": domain, "max_duration": 10}

    def find_email(self, contact, *, run_id):
        params = self._contact(contact)
        if not isinstance(run_id, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,150}", run_id):
            raise HunterBlocked("HUNTER_OPAQUE_RUN_ID_REQUIRED")
        cache_key = _hash({"name": params["full_name"].casefold(), "domain": params["domain"]})
        for retry in range(2):
            with self._db() as db:
                old = db.execute("SELECT result FROM requests WHERE cache_key=? AND state='COMPLETE' ORDER BY rowid DESC LIMIT 1", (cache_key,)).fetchone()
                if old:
                    return {**json.loads(old[0]), "cache_hit": True}
                if not self._api_key:
                    # Missing local configuration is known before any request;
                    # it must not consume capacity or create an uncertainty barrier.
                    raise HunterBlocked("HUNTER_AUTHORIZATION_REQUIRED")
                if db.execute("SELECT 1 FROM requests WHERE state IN ('RESERVED','UNKNOWN') LIMIT 1").fetchone():
                    raise HunterBlocked("HUNTER_OUTCOME_REQUIRES_RECONCILIATION")
                control = self._control(db)
                account = control.get("account")
                checked = _date((account or {}).get("checked_at"))
                if not account or not checked or self.clock() - checked > timedelta(minutes=15):
                    raise HunterBlocked("HUNTER_FRESH_ACCOUNT_CHECK_REQUIRED")
                if db.execute("SELECT COUNT(*) FROM requests").fetchone()[0] >= control["max_lookups"]:
                    raise HunterBlocked("HUNTER_INITIAL_LOOKUP_LIMIT_REACHED")
                if db.execute("SELECT COUNT(*) FROM requests WHERE run_id=?", (run_id,)).fetchone()[0] >= control["per_run_limit"]:
                    raise HunterBlocked("HUNTER_RUN_LOOKUP_LIMIT_REACHED")
                if account["safe_remaining"] < 1:
                    raise HunterBlocked("HUNTER_QUOTA_EXHAUSTED")
                next_at = _date(control.get("next_request_at"))
                wait = (next_at - self.clock()).total_seconds() if next_at else 0
                if wait > 5:
                    raise HunterBlocked("HUNTER_RATE_LIMITED_LOCAL")
                if wait > 0:
                    self.sleep(wait)
                identity = "hunter-" + uuid4().hex
                account["safe_remaining"] -= 1
                control["next_request_at"] = (self.clock() + timedelta(seconds=self.interval)).isoformat()
                self._save(db, control)
                db.execute("INSERT INTO requests(id,cache_key,run_id,state,reserved,unit,created_at) VALUES(?,?,?,'RESERVED',1,?,?)",
                           (identity, cache_key, run_id, account["unit"], self.clock().isoformat()))
            try:
                response = self._get("/email-finder", params)
            except (httpx.HTTPError, HunterBlocked):
                self._unknown(identity, "HUNTER_LOOKUP_OUTCOME_UNKNOWN")
                raise HunterBlocked("HUNTER_LOOKUP_OUTCOME_UNKNOWN") from None
            # Cost headers distinguish shared credits from separate quotas.
            try:
                used = _amount(response.headers["X-Credits-Used"])
                unit = response.headers["X-Credits-Unit"]
                if unit != account["unit"] or used > 1:
                    raise HunterBlocked("HUNTER_INVALID_CREDIT_ACCOUNTING")
            except (KeyError, HunterBlocked):
                self._unknown(identity, "HUNTER_CREDIT_ACCOUNTING_UNAVAILABLE")
                raise HunterBlocked("HUNTER_CREDIT_ACCOUNTING_UNAVAILABLE") from None
            if response.status_code != 200:
                code = {401: "HUNTER_AUTHORIZATION_REQUIRED", 403: "HUNTER_ACCESS_DENIED", 429: "HUNTER_RATE_LIMITED",
                        451: "HUNTER_PROCESSING_RESTRICTED"}.get(response.status_code, "HUNTER_LOOKUP_REJECTED")
                self._settle(identity, used, unit, "REJECTED", error=code)
                # Only an explicit zero-charge rate rejection is safe to retry.
                delay = response.headers.get("Retry-After", "")
                if response.status_code == 429 and used == 0 and retry == 0 and delay.isdigit() and int(delay) <= 2:
                    self.sleep(max(1, int(delay)))
                    continue
                raise HunterBlocked(code)
            try:
                result = self._result(response.json().get("data"), params, identity, used, unit, contact)
            except (TypeError, ValueError, AttributeError):
                self._settle(identity, used, unit, "REJECTED", error="HUNTER_INVALID_RESULT")
                raise HunterBlocked("HUNTER_INVALID_RESULT") from None
            self._settle(identity, used, unit, "COMPLETE", result=result,
                         request_id=response.headers.get("X-Request-Id"))
            return result
        raise HunterBlocked("HUNTER_RATE_LIMITED")

    def _unknown(self, identity, code):
        with self._db() as db:
            db.execute("UPDATE requests SET state='UNKNOWN',error_code=? WHERE id=?", (code, identity))

    def _settle(self, identity, used, unit, state, *, result=None, error=None, request_id=None):
        with self._db() as db:
            row = db.execute("SELECT * FROM requests WHERE id=?", (identity,)).fetchone()
            if row["state"] != "RESERVED":
                raise HunterBlocked("HUNTER_REQUEST_ALREADY_SETTLED")
            control = self._control(db)
            control["account"]["safe_remaining"] += row["reserved"] - used
            self._save(db, control)
            db.execute("UPDATE requests SET state=?,used=?,unit=?,settled_at=?,result=?,error_code=?,request_id=? WHERE id=?",
                       (state, used, unit, self.clock().isoformat(), json.dumps(result) if result else None, error,
                        str(request_id)[:150] if request_id else None, identity))

    def _result(self, data, params, identity, used, unit, contact):
        data = data or {}
        if not isinstance(data, dict):
            raise ValueError
        email = data.get("email")
        if email and (not isinstance(email, str) or not re.fullmatch(r"[^\s@]{1,100}@" + re.escape(params["domain"]), email, re.I)):
            raise ValueError
        verification = data.get("verification") or {}
        status = str(verification.get("status", "unknown")).lower() if email else "unavailable"
        if data.get("accept_all") is True:
            status = "accept_all"
        if status not in {"valid", "accept_all", "unknown", "unavailable"}:
            status = "unknown"
        provenance = data.get("provenance", "unknown")
        if provenance not in {"found", "inferred", "previously_found"}:
            provenance = "unknown"
        sources = []
        for source in (data.get("sources") or [])[:20]:
            if isinstance(source, dict):
                url = urlsplit(str(source.get("uri", "")))
                if url.scheme in {"http", "https"} and url.hostname and not url.username and not url.password:
                    sources.append({key: source.get(key) for key in ("uri", "domain", "extracted_on", "last_seen_on", "still_on_page")})
        score = data.get("score")
        if not isinstance(score, (int, float)) or isinstance(score, bool) or not 0 <= score <= 100:
            score = None
        return {"id": identity, "result_id": identity, "provider": "HUNTER_DIRECT", "cache_hit": False,
                "provider_result_id": data.get("email_id") or data.get("id"), "contact_id": contact.get("id"),
                "email": email, "employer_domain": params["domain"], "verification_status": status.upper(),
                "confidence_score": score, "provenance": provenance, "sources": sources,
                "verification_date": verification.get("date"), "checked_at": self.clock().isoformat(),
                "credits_used": used, "credits_unit": unit, "delivery_guaranteed": False,
                "private": True, "sending_supported": False}
