"""Minimal, local-only professional relationship ingestion.

CSV connections do not establish a close relationship or current employment.
Gmail searches require an exact, persisted, user-approved company scope.
"""
from __future__ import annotations

from contextlib import contextmanager
import csv
from datetime import datetime, timezone
from email.utils import getaddresses, parseaddr
import hashlib
import io
import json
from pathlib import Path
import re
import sqlite3
from urllib.parse import urlsplit, urlunsplit

from .gmail_readonly import MESSAGES_URL, OAuthSetupError
from .v2_mail import message_fields
from .v2_discovery import company_key


def _now():
    return datetime.now(timezone.utc).isoformat()


def _hash(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _text(value, limit=200):
    if not isinstance(value, str):
        return ""
    return re.sub(r"[\x00-\x1f]", " ", value).strip()[:limit]


def _domain(value):
    if not isinstance(value, str) or not re.fullmatch(r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}", value.lower()):
        raise ValueError("A verified employer domain is required")
    value = value.lower()
    if value in {"gmail.com", "outlook.com", "yahoo.com", "hotmail.com", "icloud.com", "proton.me"}:
        raise ValueError("A professional employer domain is required")
    return value


def parse_linkedin_csv(text, *, imported_at=None):
    if not isinstance(text, str) or len(text) > 5_000_000:
        raise ValueError("LinkedIn export exceeds the local size limit")
    lines = text.lstrip("\ufeff").splitlines()
    header = next((i for i, line in enumerate(lines[:20]) if "First Name" in line and "Last Name" in line and "Company" in line), None)
    if header is None:
        raise ValueError("Choose the official LinkedIn connections CSV export")
    source_hash = hashlib.sha256(text.encode()).hexdigest()
    rows, seen = [], set()
    reader = csv.DictReader(io.StringIO("\n".join(lines[header:])))
    if not {"First Name", "Last Name", "Company", "Position"} <= set(reader.fieldnames or []):
        raise ValueError("Missing professional connection columns")
    for index, item in enumerate(reader):
        if index >= 5000:
            raise ValueError("LinkedIn import is limited to 5000 connections")
        first, last = _text(item.get("First Name"), 80), _text(item.get("Last Name"), 80)
        if not first or not last:
            continue
        url = str(item.get("URL") or "").strip()
        if url:
            parsed = urlsplit(url)
            if parsed.scheme != "https" or parsed.hostname not in {"linkedin.com", "www.linkedin.com"} or not re.fullmatch(r"/in/[^/]+/?", parsed.path) or parsed.username or parsed.password:
                url = ""
            else:
                url = urlunsplit(("https", "www.linkedin.com", parsed.path.rstrip("/"), "", ""))
        # A name alone is not a stable cross-export identity. Without the
        # official profile URL keep the specific source row as its identity.
        key = url or _hash({"source_hash": source_hash, "row": index})
        identity = "connection-" + _hash(key)[:24]
        if identity in seen:
            continue
        seen.add(identity)
        company, role = _text(item.get("Company")), _text(item.get("Position"))
        rows.append({"id": identity, "name": first + " " + last, "company_id": company_key(company) if company else None,
                     "company": company, "role": role, "employer_domain": None, "current_employer_verified": False,
                     "source_url": url or None, "source": "LINKEDIN_CSV", "source_sha256": source_hash,
                     "source_row": index, "checked_at": imported_at or _now(),
                     "connected_on": _text(item.get("Connected On"), 50), "relationship_class": "LINKEDIN_CONNECTION",
                     "relationship_confirmed": False, "relevance": "LOW", "evidence_refs": ["linkedin-" + source_hash[:24]],
                     "close_relationship_assumed": False, "willingness_to_refer": "UNKNOWN", "private": True})
    return {"source": "LINKEDIN_CSV", "source_sha256": source_hash, "contacts": rows,
            "count": len(rows), "email_addresses_imported": 0, "network_calls": 0}


class RelationshipImports:
    def __init__(self, data_dir, mail=None, clock=None):
        self.directory = Path(data_dir)
        self.directory.mkdir(parents=True, exist_ok=True)
        self.path = self.directory / "relationship-imports.sqlite3"
        self.mail, self.clock = mail, clock or _now
        with self._db() as db:
            db.executescript("""
            CREATE TABLE IF NOT EXISTS records(kind TEXT,id TEXT,data TEXT NOT NULL,PRIMARY KEY(kind,id));
            CREATE TABLE IF NOT EXISTS mail_receipts(id TEXT PRIMARY KEY,scope_key TEXT,message_id TEXT,
              raw TEXT,parsed TEXT,UNIQUE(scope_key,message_id));
            """)

    @contextmanager
    def _db(self):
        db = sqlite3.connect(self.path, timeout=30)
        db.row_factory = sqlite3.Row
        try:
            db.execute("PRAGMA journal_mode=WAL")
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    @staticmethod
    def _put(db, kind, identity, data):
        db.execute("INSERT INTO records VALUES(?,?,?) ON CONFLICT(kind,id) DO UPDATE SET data=excluded.data",
                   (kind, identity, json.dumps(data)))

    def import_linkedin_csv(self, text):
        result = parse_linkedin_csv(text, imported_at=self.clock())
        with self._db() as db:
            existing = db.execute("SELECT data FROM records WHERE kind='linkedin_import' AND id=?", (result["source_sha256"],)).fetchone()
            if existing:
                return {**json.loads(existing[0]), "cache_hit": True}
            result["imported_at"] = self.clock()
            self._put(db, "linkedin_import", result["source_sha256"], result)
            for contact in result["contacts"]:
                self._put(db, "contact", contact["id"], contact)
        return {**result, "cache_hit": False}

    @staticmethod
    def scope(company_id, employer_domain, *, days=30, max_messages=5):
        if not isinstance(company_id, str) or not re.fullmatch(r"[a-z0-9-]{1,80}", company_id):
            raise ValueError("Choose one company scope")
        domain = _domain(employer_domain)
        if type(days) is not int or not 1 <= days <= 90 or type(max_messages) is not int or not 1 <= max_messages <= 5:
            raise ValueError("Professional history is limited to 90 days and five messages per company")
        value = {"company_id": company_id, "employer_domain": domain, "days": days, "max_messages": max_messages,
                 "purpose": "PROFESSIONAL_APPLICATION_RECRUITING_REFERRAL", "read_only": True,
                 "include_personal_conversations": False, "follow_pagination": False}
        return {**value, "scope_key": _hash(value)}

    def approve_scope(self, scope, *, confirmed=False):
        if confirmed is not True:
            raise ValueError("Explicit approval of the exact company mailbox scope is required")
        current = self.scope(scope.get("company_id"), scope.get("employer_domain"), days=scope.get("days"), max_messages=scope.get("max_messages"))
        if current != scope:
            raise ValueError("Review the exact bounded scope")
        with self._db() as db:
            self._put(db, "scope", scope["scope_key"], {**scope, "approved_at": self.clock()})
        return {"scope_key": scope["scope_key"], "approved": True}

    def sync_professional_history(self, scope_key):
        with self._db() as db:
            row = db.execute("SELECT data FROM records WHERE kind='scope' AND id=?", (scope_key,)).fetchone()
        if not row:
            raise ValueError("The company-specific mailbox scope has not been approved")
        scope = json.loads(row[0])
        if self.mail is None:
            raise OAuthSetupError("GMAIL_CONNECTION_REQUIRED")
        domain = scope["employer_domain"]
        # Fixed professional subject criteria plus a strict employer-domain
        # sender/recipient fence. Callers cannot inject a raw Gmail query.
        query = (f"newer_than:{scope['days']}d -in:spam -in:trash {{from:(@{domain}) to:(@{domain})}} "
                 '{subject:"referral" subject:"recruit" subject:"application" subject:"interview" '
                 'subject:"applying" subject:"offer of employment"}')
        page = self.mail._message_get(MESSAGES_URL, {"q": query, "maxResults": scope["max_messages"],
                  "includeSpamTrash": "false", "fields": "messages(id,threadId),nextPageToken,resultSizeEstimate"})
        messages = page.get("messages", [])
        if not isinstance(messages, list):
            raise OAuthSetupError("INVALID_MAIL_RESPONSE")
        results, fetched, reused, skipped = [], 0, 0, 0
        for item in messages[:scope["max_messages"]]:
            message_id = str(item.get("id", "")) if isinstance(item, dict) else ""
            if not re.fullmatch(r"[A-Za-z0-9_-]{1,160}", message_id):
                skipped += 1
                continue
            with self._db() as db:
                receipt = db.execute("SELECT * FROM mail_receipts WHERE scope_key=? AND message_id=?", (scope_key, message_id)).fetchone()
            if receipt and receipt["parsed"]:
                results.append(json.loads(receipt["parsed"]));reused += 1
                continue
            raw = json.loads(receipt["raw"]) if receipt else self.mail._message_get(MESSAGES_URL + "/" + message_id,
                  {"format": "full", "fields": "id,threadId,internalDate,payload,historyId"})
            if raw.get("id") != message_id or len(json.dumps(raw)) > 2_000_000:
                skipped += 1
                continue
            identity = receipt["id"] if receipt else "professional-mail-" + _hash({"scope":scope_key,"message":message_id})[:24]
            if not receipt:
                fetched += 1
                with self._db() as db:
                    db.execute("INSERT OR IGNORE INTO mail_receipts VALUES(?,?,?,?,NULL)", (identity, scope_key, message_id, json.dumps(raw)))
            result = self._parse_professional(raw, scope, identity)
            with self._db() as db:
                db.execute("UPDATE mail_receipts SET parsed=? WHERE id=?", (json.dumps(result), identity))
                if result.get("contact"):
                    self._put(db, "contact", result["contact"]["id"], result["contact"])
                if result.get("interaction"):
                    self._put(db, "interaction", result["interaction"]["id"], result["interaction"])
            results.append(result)
        output = {"scope_key": scope_key, "company_id": scope["company_id"], "checked_at": self.clock(),
                  "messages_found": len(messages), "messages_fetched": fetched, "receipts_reused": reused,
                  "messages_out_of_scope": sum(r.get("status") == "OUT_OF_SCOPE" for r in results) + skipped,
                  "professional_observations": sum(r.get("status") == "OBSERVED" for r in results),
                  "contact_proposals": sum(bool(r.get("contact")) for r in results),
                  "has_more": bool(page.get("nextPageToken")), "history_complete": False,
                  "mailbox_mutations": 0, "model_calls": 0, "results": results}
        with self._db() as db:
            self._put(db, "sync", _hash({"scope":scope_key,"checked_at":output["checked_at"]}), output)
        return output

    def _parse_professional(self, raw, scope, receipt_id):
        fields = message_fields(raw)
        subject = fields["subject"].casefold()
        if not re.search(r"\b(referral|recruit\w*|application|interview\w*|applying|offer of employment)\b", subject):
            return {"receipt_id": receipt_id, "status": "OUT_OF_SCOPE"}
        addresses = getaddresses([fields["headers"].get("from", ""), fields["headers"].get("to", "")])
        peers = [(name, email.lower()) for name, email in addresses if email.rsplit("@",1)[-1].lower() == scope["employer_domain"]]
        if not peers:
            return {"receipt_id": receipt_id, "status": "OUT_OF_SCOPE"}
        kind = "REFERRAL_CORRESPONDENCE" if "referral" in subject else "RECRUITER_CORRESPONDENCE" if "recruit" in subject else "INTERVIEW_CORRESPONDENCE" if "interview" in subject else "APPLICATION_CORRESPONDENCE"
        interaction = {"id": receipt_id, "kind": kind, "occurred_at": fields["timestamp"], "source": "GMAIL_PROFESSIONAL",
                       "evidence_ref": receipt_id, "confirmed": True, "confirmation_scope": "MESSAGE_EXISTENCE_ONLY",
                       "company_id": scope["company_id"], "application_confirmed": False, "referral_confirmed": False,
                       "thread_id": fields["thread_id"], "requires_identity_review": True, "private": True}
        contact = None
        for name, email in peers:
            if not name.strip() or re.search(r"no.?reply|notification|careers|jobs|recruiting|talent|support|automated", email.split("@")[0], re.I):
                continue
            contact = {"id": "mail-contact-" + _hash(email)[:24], "name": _text(name, 120),
                       "company_id": scope["company_id"], "role": "UNCONFIRMED", "employer_domain": scope["employer_domain"],
                       "current_employer_verified": False, "source_url": None, "source": "GMAIL_PROFESSIONAL",
                       "checked_at": self.clock(), "relationship_class": "UNCONFIRMED_MATCH", "relationship_confirmed": False,
                       "relevance": "LOW", "evidence_refs": [receipt_id], "professional_email": email,
                       "email_source": "OBSERVED_CORRESPONDENCE", "private": True}
            interaction["contact_id"] = contact["id"]
            break
        return {"receipt_id": receipt_id, "status": "OBSERVED", "contact": contact, "interaction": interaction}

    def contacts(self, company_id=None):
        with self._db() as db:
            rows = [json.loads(r[0]) for r in db.execute("SELECT data FROM records WHERE kind='contact'")]
        return [r for r in rows if company_id is None or r.get("company_id") == company_id]

    def interactions(self, contact_id=None):
        with self._db() as db:
            rows = [json.loads(r[0]) for r in db.execute("SELECT data FROM records WHERE kind='interaction'")]
        return [r for r in rows if contact_id is None or r.get("contact_id") == contact_id]
