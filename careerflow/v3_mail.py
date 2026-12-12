"""Incremental, read-only mailbox receipts and explicitly observed history.

Raw messages and match evidence are private local records. Native activities
receive only opaque batch/receipt references. No provider model or send exists.
"""
from __future__ import annotations

from contextlib import contextmanager, nullcontext
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import threading
import time
from uuid import uuid4

from .v2_mail import message_fields, normalize_response, parse_linkedin_alert
from .v2_discovery import canonical_url


MAIL_STAGES = ("fetch", "process", "finalize")
PURPOSE_LIMITS = {"linkedin_alerts": 10, "application_responses": 5}


def _now():
    return datetime.now(timezone.utc).isoformat()


class V3MailService:
    def __init__(self, v2_service, data_dir=None, mail=None, event_flusher=None, job_importer=None):
        self.v2 = v2_service
        self.mail = mail or v2_service.mail
        self.event_flusher = event_flusher
        self.job_importer = job_importer
        self.directory = Path(data_dir or (v2_service.data_dir / "v3-mail"))
        self.directory.mkdir(parents=True, exist_ok=True)
        self.path = self.directory / "v3-mail.sqlite3"
        self._lock = threading.RLock()
        with self._db() as db:
            db.executescript("""
            CREATE TABLE IF NOT EXISTS batches(id TEXT PRIMARY KEY,status TEXT,data TEXT);
            CREATE TABLE IF NOT EXISTS receipts(id TEXT PRIMARY KEY,profile_id TEXT,purpose TEXT,message_id TEXT,
              state TEXT,raw TEXT,parsed TEXT,delivery TEXT,parse_count INTEGER DEFAULT 0,
              UNIQUE(profile_id,purpose,message_id));
            CREATE TABLE IF NOT EXISTS observations(receipt_id TEXT PRIMARY KEY,profile_id TEXT,data TEXT);
            CREATE TABLE IF NOT EXISTS batch_receipts(batch_id TEXT,receipt_id TEXT,parse_count INTEGER,state TEXT,
              PRIMARY KEY(batch_id,receipt_id));
            CREATE TABLE IF NOT EXISTS alert_imports(receipt_id TEXT,job_key TEXT,batch_id TEXT,job_id TEXT,
              created_in_catalog INTEGER,PRIMARY KEY(receipt_id,job_key));
            CREATE TABLE IF NOT EXISTS attempts(seq INTEGER PRIMARY KEY,batch_id TEXT,stage TEXT,unit_id TEXT,
              pid INTEGER,started_at TEXT,duration_ms REAL,status TEXT,error_code TEXT,artifact_reused INTEGER);
            """)
        try:
            os.chmod(self.path, 0o600)
        except OSError:
            pass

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

    def _receipt(self, identity):
        with self._db() as db:
            row = db.execute("SELECT * FROM receipts WHERE id=?", (identity,)).fetchone()
        if not row:
            raise ValueError("Unknown private mail receipt")
        value = dict(row)
        for field in ("raw", "parsed", "delivery"):
            value[field] = json.loads(value[field]) if value[field] else None
        return value

    def batch(self, identity):
        with self._db() as db:
            row = db.execute("SELECT data FROM batches WHERE id=?", (identity,)).fetchone()
        if not row:
            raise ValueError("Unknown V3 mail batch")
        return json.loads(row[0])

    def _save_batch(self, value):
        with self._db() as db:
            db.execute("UPDATE batches SET status=?,data=? WHERE id=?", (value["status"], json.dumps(value), value["id"]))

    def batches(self):
        with self._db() as db:
            return [json.loads(row[0]) for row in db.execute("SELECT data FROM batches ORDER BY rowid DESC")]

    def create_batch(self, purpose="application_responses", profile_id="private", max_messages=None, days=7):
        if purpose not in PURPOSE_LIMITS:
            raise ValueError("Choose scoped LinkedIn alerts or application responses")
        limit = PURPOSE_LIMITS[purpose] if max_messages is None else max_messages
        if type(limit) is not int or not 1 <= limit <= PURPOSE_LIMITS[purpose] or type(days) is not int or not 1 <= days <= 7:
            raise ValueError("Mail reads are limited to ten alerts or five responses from at most seven days")
        profile = self.v2.profile(profile_id)
        if profile.get("kind") != "private":
            raise ValueError("Real mailbox processing requires the private profile; synthetic records stay separate")
        identity = uuid4().hex
        value = {"id": identity, "workflow_id": "cf-v3-mail-" + identity, "status": "CREATED", "profile_id": profile_id,
                 "purpose": purpose, "max_messages": limit, "days": days, "created_at": _now(), "receipt_ids": [],
                 "fetch_complete": False, "counts": {}, "history_complete": False, "protocol_version": 3}
        with self._db() as db:
            db.execute("INSERT INTO batches VALUES(?,?,?)", (identity, value["status"], json.dumps(value)))
        return value

    def mark_scheduled(self, identity):
        value = self.batch(identity)
        if value["status"] == "CREATED":
            value["status"] = "RUNNING"
            self._save_batch(value)

    def _applications(self, profile_id):
        result = []
        for run in self.v2.runs():
            if run.get("kind") != "opportunity" or run.get("profile_id") != profile_id:
                continue
            job = self.v2.job(run["job_id"])
            if job.get("mode") == "FIXTURE":
                continue
            result.append(self.v2._mail_application(run))
        return result

    def _fetch(self, batch):
        if batch["fetch_complete"]:
            return True
        client = self.mail._client() if hasattr(self.mail, "_client") else self.mail
        page = client.search_messages(purpose=batch["purpose"], max_messages=batch["max_messages"], days=batch["days"])
        refs, reads, cached, failed = [], 0, 0, 0
        for item in page["messages"][:batch["max_messages"]]:
            message_id = str(item.get("id", ""))
            if not re.fullmatch(r"[A-Za-z0-9_-]{1,160}", message_id):
                failed += 1
                continue
            with self._db() as db:
                existing = db.execute("SELECT id FROM receipts WHERE profile_id=? AND purpose=? AND message_id=?",
                                      (batch["profile_id"], batch["purpose"], message_id)).fetchone()
            if existing:
                refs.append(existing[0]); cached += 1
                continue
            # Reuse the already authorized V2 raw cache when it exists. This
            # does not re-read Gmail or rewrite prior V2 processing history.
            legacy = getattr(self.mail, "directory", self.directory) / (hashlib.sha256(message_id.encode()).hexdigest()[:24] + ".json")
            try:
                if legacy.is_file():
                    message = json.loads(legacy.read_text(encoding="utf-8")); cached += 1
                else:
                    message = client.get_message(message_id, purpose=batch["purpose"]); reads += 1
                if message.get("id") != message_id:
                    raise ValueError("Message identity mismatch")
                ref = "mail-" + uuid4().hex
                with self._db() as db:
                    db.execute("INSERT OR IGNORE INTO receipts(id,profile_id,purpose,message_id,state,raw) VALUES(?,?,?,?,?,?)",
                               (ref, batch["profile_id"], batch["purpose"], message_id, "FETCHED", json.dumps(message)))
                    ref = db.execute("SELECT id FROM receipts WHERE profile_id=? AND purpose=? AND message_id=?",
                                     (batch["profile_id"], batch["purpose"], message_id)).fetchone()[0]
                refs.append(ref)
            except Exception:
                failed += 1
        # Pending local deliveries are still recoverable if the message has
        # aged out of the next search page. Reuse those already-authorized raw
        # receipts without another GET, keeping processing itself bounded.
        with self._db() as db:
            pending = [row[0] for row in db.execute(
                "SELECT id FROM receipts WHERE profile_id=? AND purpose=? AND state IN ('FETCHED','PARSED') ORDER BY rowid",
                (batch["profile_id"], batch["purpose"]))]
        processing_refs = list(dict.fromkeys(pending + refs))
        with self._db() as db:
            for ref in processing_refs[:batch["max_messages"]]:
                row = db.execute("SELECT parse_count,state FROM receipts WHERE id=?", (ref,)).fetchone()
                db.execute("INSERT OR IGNORE INTO batch_receipts VALUES(?,?,?,?)", (batch["id"], ref, row[0], row[1]))
        batch.update(receipt_ids=processing_refs[:batch["max_messages"]], fetch_complete=True,
                     fetch_counts={"messages_found": len(page["messages"]), "messages_fetched": reads,
                                   "raw_cache_hits": cached, "fetch_errors": failed, "has_more": bool(page.get("has_more")),
                                   "pending_local_replayed": sum(ref not in refs for ref in processing_refs[:batch["max_messages"]]),
                                   "deferred_local_receipts": max(0, len(processing_refs)-batch["max_messages"])})
        self._save_batch(batch)
        return False

    def _parse(self, receipt):
        if receipt["parsed"] is not None:
            return receipt["parsed"], True
        if receipt["purpose"] == "linkedin_alerts":
            parsed = {"jobs": parse_linkedin_alert(receipt["raw"]), "category": "UNVERIFIED_ALERT"}
        else:
            applications = self._applications(receipt["profile_id"])
            event = normalize_response(receipt["raw"], applications)
            fields = message_fields(receipt["raw"])
            candidates = [app for app in applications if app["id"] in event.get("candidate_application_ids", [])]
            hints = {}
            patterns = {"company": r"(?:applying|application)\s+(?:to|at)\s+([A-Za-z][A-Za-z0-9 &.-]{1,70}?)(?=\s+for\b|[.!\n]|$)",
                        "title": r"(?:applying for|application for|for the)\s+([A-Za-z][A-Za-z0-9 /&()-]{3,100}?)(?=\s+(?:position|role|at)\b|[.!\n]|$)",
                        "requisition_id": r"(?:requisition|req|job id|position id)\s*[:#-]?\s*([A-Za-z0-9_-]{3,40})\b"}
            for key, pattern in patterns.items():
                match = re.search(pattern, fields["subject"] + "\n" + fields["text"], re.I)
                hints[key] = match.group(1).strip() if match else None
            parsed = {"event": event, "category": "EMAIL_OBSERVED" if event["match_status"] == "MATCHED" else "INFERRED_NEEDS_REVIEW",
                      "review": {"receipt_id": receipt["id"], "event_id": event["id"], "type": event["type"],
                                 "timestamp": fields["timestamp"], "thread_id": fields["thread_id"],
                                 "inferred_fields": hints, "inferred_fields_verified": False,
                                 "classification_method": "LOCAL_HEURISTIC", "match_status": event["match_status"],
                                 "candidates": [{key: app.get(key) for key in ("id", "run_id", "company_id", "company", "title", "requisition_id")} for app in candidates],
                                 "review_reason": event.get("review_reason"), "match_reasons": event.get("match_reasons", [])}}
        with self._db() as db:
            db.execute("UPDATE receipts SET state='PARSED',parsed=?,parse_count=parse_count+1 WHERE id=?",
                       (json.dumps(parsed), receipt["id"]))
        return parsed, False

    def _import_alert(self, job):
        if self.job_importer:
            return self.job_importer(job)
        url = canonical_url(job.get("application_url") or job.get("canonical_url"))
        old = next((row for row in self.v2.jobs() if (row.get("application_url") or row.get("canonical_url"))
                    and canonical_url(row.get("application_url") or row.get("canonical_url")) == url), None)
        if old and old.get("open_verified"):
            job = {**old, "provenance": old.get("provenance", []) + job.get("provenance", [])}
        return self.v2.import_job(job)

    def _observation(self, receipt, parsed, user_confirmed=False):
        event = parsed["event"]
        run_id = event.get("run_id")
        job = self.v2.job(self.v2.run(run_id)["job_id"]) if run_id else {}
        hints = parsed.get("review", {}).get("inferred_fields", {})
        return {"id": receipt["id"], "profile_id": receipt["profile_id"], "run_id": run_id,
                "company_id": job.get("company_id"), "company": job.get("company") or hints.get("company"),
                "title": job.get("title") or hints.get("title"),
                "requisition_id": job.get("requisition_id") or hints.get("requisition_id"), "observed_at": event.get("timestamp"),
                "field_source": "APPLICATION_RECORD" if run_id else "LOCAL_INFERENCE_UNVERIFIED",
                "event_type": event["type"], "category": "USER_CONFIRMED_EMAIL_ASSOCIATION" if user_confirmed else parsed["category"],
                "classification_method": "LOCAL_HEURISTIC", "application_confirmation_observed": event["type"] == "APPLICATION_CONFIRMATION" and bool(run_id),
                "submission_method": "NOT_INFERRED", "applied_at": None, "mode": "LIVE", "history_complete": False}

    def _import_receipt_job(self, receipt_id, batch_id, job):
        key = hashlib.sha256(json.dumps(job, sort_keys=True).encode()).hexdigest()
        with self._db() as db:
            prior = db.execute("SELECT job_id FROM alert_imports WHERE receipt_id=? AND job_key=?", (receipt_id, key)).fetchone()
        if prior:
            return prior[0]
        # Compare and import under the same domain lock as other local imports.
        # A receipt journal also preserves individual jobs if a later import fails.
        with getattr(self.v2, "_lock", nullcontext()):
            known = {row["id"] for row in self.v2.jobs()}
            imported = self._import_alert(job)
            with self._db() as db:
                db.execute("INSERT OR IGNORE INTO alert_imports VALUES(?,?,?,?,?)",
                           (receipt_id, key, batch_id, imported["id"], int(imported["id"] not in known)))
        return imported["id"]

    def _process(self, receipt_id, batch_id=None):
        receipt = self._receipt(receipt_id)
        if receipt["state"] in {"DELIVERED", "IGNORED", "USER_MATCHED"}:
            return True
        parsed, reused = self._parse(receipt)
        if receipt["purpose"] == "linkedin_alerts":
            job_ids = [self._import_receipt_job(receipt_id, batch_id, job) for job in parsed["jobs"]]
            delivery = {"opportunities_imported": len(job_ids), "job_ids": job_ids}
            observation = None
        else:
            event = parsed["event"]
            matched = event["match_status"] == "MATCHED"
            # V2's stable event IDs make redelivery safe if its commit succeeds
            # and this receipt's acknowledgement is interrupted.
            delivery = self.v2.record_mail_events([event] if matched else [], [] if matched else [event])
            observation = self._observation(receipt, parsed)
        with self._db() as db:
            if observation:
                db.execute("INSERT OR REPLACE INTO observations VALUES(?,?,?)", (receipt_id, receipt["profile_id"], json.dumps(observation)))
            db.execute("UPDATE receipts SET state='DELIVERED',delivery=? WHERE id=?", (json.dumps(delivery), receipt_id))
        if self.event_flusher:
            # The domain outbox is durable. A failed wakeup remains pending;
            # repeating parsing or Gmail reads is unnecessary.
            try:
                self.event_flusher()
            except Exception:
                pass
        return reused

    def _flush(self):
        if not self.event_flusher:
            return True
        try:
            self.event_flusher()
            pending = getattr(self.v2, "pending_mail_events", None)
            return not pending() if pending else True
        except Exception:
            return False

    def run_activity(self, batch_id, stage, unit_id=None):
        if stage not in MAIL_STAGES:
            raise ValueError("Unsupported V3 mailbox stage")
        started, stamp = time.perf_counter(), _now()
        with self._lock:
            batch, reused, error = self.batch(batch_id), False, None
            try:
                if stage == "fetch":
                    reused = self._fetch(batch)
                    batch = self.batch(batch_id)
                    status = "MAIL_FETCHED"
                elif stage == "process":
                    if unit_id not in batch["receipt_ids"]:
                        raise ValueError("Mail receipt does not belong to this batch")
                    reused = self._process(unit_id, batch_id)
                    status = "MAIL_PROCESSED"
                else:
                    receipts = [self._receipt(ref) for ref in batch["receipt_ids"]]
                    with self._db() as db:
                        baselines = {row["receipt_id"]: dict(row) for row in db.execute("SELECT * FROM batch_receipts WHERE batch_id=?", (batch_id,))}
                        imported = [dict(row) for row in db.execute("SELECT job_id,created_in_catalog FROM alert_imports WHERE batch_id=?", (batch_id,))]
                    available = len(baselines) == len(receipts)
                    terminal = {"DELIVERED", "USER_MATCHED", "IGNORED"}
                    distinct_jobs = {identity for receipt in receipts for identity in (receipt["delivery"] or {}).get("job_ids", [])}
                    distinct_jobs.update(row["job_id"] for row in imported)
                    new_jobs = {row["job_id"] for row in imported if row["created_in_catalog"]}
                    counts = {**batch.get("fetch_counts", {}), "messages_processed": sum(r["state"] in {"DELIVERED", "USER_MATCHED", "IGNORED"} for r in receipts),
                              "pending_delivery": sum(r["state"] not in {"DELIVERED", "USER_MATCHED", "IGNORED"} for r in receipts),
                              "response_matches": sum((r["parsed"] or {}).get("category") == "EMAIL_OBSERVED" for r in receipts),
                              "review_items": sum((r["parsed"] or {}).get("category") == "INFERRED_NEEDS_REVIEW" and r["state"] not in {"IGNORED", "USER_MATCHED"} for r in receipts),
                              "opportunities_extracted": sum(len((r["parsed"] or {}).get("jobs", [])) for r in receipts),
                              "incremental_metrics_available": available,
                              "messages_newly_parsed": sum(r["parse_count"] > baselines[r["id"]]["parse_count"] for r in receipts) if available else None,
                              "parsed_receipts_reused": sum(baselines[r["id"]]["parse_count"] > 0 for r in receipts) if available else None,
                              "processing_receipts_reused": sum(baselines[r["id"]]["state"] in terminal for r in receipts) if available else None,
                              "messages_delivered_this_batch": sum(baselines[r["id"]]["state"] not in terminal and r["state"] in terminal for r in receipts) if available else None,
                              "opportunities_distinct": len(distinct_jobs),
                              "opportunities_newly_imported": len(new_jobs) if available else None,
                              "existing_opportunities_reused": len(distinct_jobs-new_jobs) if available else None,
                              "opportunities_imported_this_batch": len({row["job_id"] for row in imported}) if available else None,
                              "aggregate_count_scope": "messages_processed and opportunities_extracted include cached receipt results; neither means newly discovered",
                              "outbox_delivery_pending": not self._flush(), "mailbox_mutations": 0, "model_calls": 0}
                    status = "PARTIAL" if counts["pending_delivery"] or counts.get("fetch_errors") or counts["outbox_delivery_pending"] or not batch["fetch_complete"] else "COMPLETE"
                    batch.update(status=status, counts=counts, completed_at=_now())
                    self._save_batch(batch)
            except Exception:
                status = "BLOCKED"
                error = {"fetch": "MAIL_FETCH_FAILED", "process": "MAIL_DELIVERY_OR_PROCESSING_FAILED", "finalize": "MAIL_FINALIZATION_FAILED"}[stage]
            result = {"ok": error is None, "batch_id": batch_id, "unit_id": unit_id, "status": status,
                      "result_ref": unit_id or "mail-batch-"+batch_id, "error_code": error,
                      "unit_ids": batch.get("receipt_ids", []) if stage == "fetch" else [],
                      "counts": batch.get("counts", {}) if stage == "finalize" else {}}
            with self._db() as db:
                db.execute("INSERT INTO attempts(batch_id,stage,unit_id,pid,started_at,duration_ms,status,error_code,artifact_reused) VALUES(?,?,?,?,?,?,?,?,?)",
                           (batch_id, stage, unit_id, os.getpid(), stamp, round((time.perf_counter()-started)*1000, 2), status, error, int(reused)))
            return result

    def attempts(self, batch_id):
        with self._db() as db:
            return [dict(row) for row in db.execute("SELECT stage,unit_id,pid,started_at,duration_ms,status,error_code,artifact_reused FROM attempts WHERE batch_id=? ORDER BY seq", (batch_id,))]

    def review_items(self, profile_id="private"):
        with self._db() as db:
            rows = db.execute("SELECT id,parsed,state FROM receipts WHERE profile_id=? AND purpose='application_responses' AND parsed IS NOT NULL", (profile_id,)).fetchall()
        return [{**json.loads(row["parsed"])["review"], "delivery_state": row["state"]} for row in rows
                if json.loads(row["parsed"]).get("category") == "INFERRED_NEEDS_REVIEW" and row["state"] not in {"IGNORED", "USER_MATCHED"}]

    def resolve_review(self, receipt_id, run_id, confirmed=False):
        if confirmed is not True:
            raise ValueError("Explicit confirmation of this email/application association is required")
        with self._lock:
            receipt = self._receipt(receipt_id)
            run = self.v2.run(run_id)
            if run.get("profile_id") != receipt["profile_id"] or self.v2.job(run["job_id"]).get("mode") == "FIXTURE":
                raise ValueError("A real email cannot be associated with another profile or a synthetic application")
            parsed = receipt["parsed"]
            if not parsed or "event" not in parsed or parsed["event"]["type"] == "UNKNOWN":
                raise ValueError("Unknown or unrelated message types cannot be matched automatically")
            if receipt["state"] == "USER_MATCHED":
                if parsed["event"].get("run_id") != run_id:
                    raise ValueError("A confirmed message association cannot be moved silently")
                return {"receipt_id": receipt_id, "run_id": run_id, "status": "USER_MATCHED", "duplicate": True}
            self._process(receipt_id)
            self.v2.resolve_mail_review(parsed["event"]["id"], run_id)
            parsed["event"].update(run_id=run_id, application_id=run_id, match_status="USER_CONFIRMED")
            parsed["category"] = "USER_CONFIRMED_EMAIL_ASSOCIATION"
            observation = self._observation(receipt, parsed, True)
            with self._db() as db:
                db.execute("UPDATE receipts SET state='USER_MATCHED',parsed=? WHERE id=?", (json.dumps(parsed), receipt_id))
                db.execute("INSERT OR REPLACE INTO observations VALUES(?,?,?)", (receipt_id, receipt["profile_id"], json.dumps(observation)))
            delivered = self._flush()
            return {"receipt_id": receipt_id, "run_id": run_id, "status": "USER_MATCHED", "duplicate": False,
                    "outbox_delivery_pending": not delivered}

    def dismiss_review(self, receipt_id, confirmed=False):
        if confirmed is not True:
            raise ValueError("Explicit dismissal is required")
        receipt = self._receipt(receipt_id)
        if receipt["state"] == "USER_MATCHED" or (receipt.get("parsed") or {}).get("category") != "INFERRED_NEEDS_REVIEW":
            raise ValueError("Only an unconfirmed review item can be dismissed")
        with self._db() as db:
            db.execute("UPDATE receipts SET state='IGNORED' WHERE id=?", (receipt_id,))
            db.execute("DELETE FROM observations WHERE receipt_id=?", (receipt_id,))
        return {"receipt_id": receipt_id, "status": "IGNORED"}

    def history(self, profile_id="private"):
        with self._db() as db:
            observed = [json.loads(row[0]) for row in db.execute("SELECT data FROM observations WHERE profile_id=? ORDER BY rowid DESC", (profile_id,))]
        return {"profile_id": profile_id, "history_complete": False, "observations": observed,
                "scope": "Email observations and explicit associations; manual submission history remains separately authoritative."}
