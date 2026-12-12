"""Durable private referrals: manual communications, source-backed decisions."""
from __future__ import annotations
import asyncio
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import inspect
import json
import math
import os
from pathlib import Path
import re
import sqlite3
import threading
from uuid import uuid4
from urllib.parse import urlsplit
from .core import evaluate_policy, parse_date
from .referral_memory import ReferralMemory
from .storage import digest
from .v2 import _redact
from .v2_discovery import ats_identity, canonical_url, company_key, DiscoveryError

UTC = timezone.utc
STAGES = ("research", "contacts", "hunter", "strategy", "materials", "draft")
EVENTS = {"draft_reviewed", "outreach_sent", "referral_response", "application_confirmed", "response", "job_closed", "wait_longer", "resume", "close"}
TERMINAL = {"CLOSED", "REJECTED", "INTERVIEWING", "OFFER"}
RELATIONSHIPS = {"PUBLIC_PROFESSIONAL", "LINKEDIN_CONNECTION", "CONFIRMED_INTERACTION", "KNOWN_REFERRAL", "RECRUITER_RELATIONSHIP", "UNCONFIRMED_MATCH"}
ACTIVITY_ERRORS = {"HUNTER_UNAVAILABLE", "HUNTER_RESULT_UNAVAILABLE", "VERIFIED_EVIDENCE_REQUIRED", "EMPLOYER_RECHECK_FAILED", "EMPLOYER_RECHECK_INCOMPLETE"}
_ID = re.compile(r"[A-Za-z0-9_.:-]{1,180}\Z")

def identifier(value):
    if not isinstance(value, str) or not _ID.fullmatch(value): raise ValueError("An opaque identifier is required")
    return value

def _call(value):
    return asyncio.run(value) if inspect.isawaitable(value) else value

class ReferralService:
    def __init__(self, v2, research=None, hunter=None, data_dir=None, *, memory_mode="relate", clock=None, verifier=None):
        self.v2, self.research, self.hunter = v2, research, hunter
        self.directory = Path(data_dir or v2.data_dir / "referrals")
        self.directory.mkdir(parents=True, exist_ok=True)
        self.path = self.directory / "referrals.sqlite3"
        self.clock = clock or (lambda: datetime.now(UTC))
        self.memory_mode, self.verifier = memory_mode, verifier
        self._lock, self._memories = threading.RLock(), {}
        with self._db() as db:
            db.executescript("""
            CREATE TABLE IF NOT EXISTS records(kind TEXT,id TEXT,data TEXT,PRIMARY KEY(kind,id));
            CREATE TABLE IF NOT EXISTS events(seq INTEGER PRIMARY KEY AUTOINCREMENT,id TEXT UNIQUE,run_id TEXT,name TEXT,payload TEXT,processed INTEGER DEFAULT 0,delivered INTEGER DEFAULT 0,result TEXT);
            CREATE TABLE IF NOT EXISTS activity_cache(run_id TEXT,stage TEXT,input_hash TEXT,result_ref TEXT,data TEXT,PRIMARY KEY(run_id,stage,input_hash));
            CREATE TABLE IF NOT EXISTS attempts(seq INTEGER PRIMARY KEY AUTOINCREMENT,run_id TEXT,stage TEXT,pid INTEGER,at TEXT,result_ref TEXT,reused INTEGER,error_code TEXT);
            CREATE TABLE IF NOT EXISTS outreach_keys(key TEXT PRIMARY KEY,run_id TEXT,sent_at TEXT);
            CREATE TABLE IF NOT EXISTS audit(seq INTEGER PRIMARY KEY AUTOINCREMENT,run_id TEXT,event TEXT,at TEXT,data TEXT);
            """)
    @contextmanager
    def _db(self):
        db = sqlite3.connect(self.path, timeout=30); db.row_factory = sqlite3.Row
        db.execute("PRAGMA journal_mode=WAL")
        try:
            yield db; db.commit()
        except BaseException:
            db.rollback(); raise
        finally: db.close()
    @staticmethod
    def _get(db, kind, identity):
        row = db.execute("SELECT data FROM records WHERE kind=? AND id=?", (kind, identity)).fetchone()
        return json.loads(row[0]) if row else None
    @staticmethod
    def _put(db, kind, identity, value):
        db.execute("INSERT INTO records VALUES(?,?,?) ON CONFLICT(kind,id) DO UPDATE SET data=excluded.data", (kind, identity, json.dumps(value)))
    def _all(self, kind):
        with self._db() as db: return [json.loads(row[0]) for row in db.execute("SELECT data FROM records WHERE kind=? ORDER BY id", (kind,))]
    def now(self): return parse_date(self.clock()).isoformat()
    def _audit(self, db, run_id, event, details=None):
        db.execute("INSERT INTO audit(run_id,event,at,data) VALUES(?,?,?,?)", (run_id, event, self.now(), json.dumps(details or {})))

    def upsert_contact(self, contact, profile_id="private"):
        value = json.loads(json.dumps(contact))
        for field in ("id", "name", "company_id", "role"):
            if not isinstance(value.get(field), str) or not value[field].strip() or len(value[field]) > 200: raise ValueError("A bounded professional identity and role are required")
        identifier(value["id"]); self.v2.profile(profile_id)
        value["profile_id"] = profile_id; value["company_id"] = company_key(value["company_id"])
        value.setdefault("relationship_class", "PUBLIC_PROFESSIONAL")
        if value["relationship_class"] not in RELATIONSHIPS: raise ValueError("Unknown relationship class")
        evidence = value.get("evidence_refs", [])
        if not isinstance(evidence, list) or len(evidence) > 20 or any(not isinstance(x, str) or len(x) > 200 for x in evidence): raise ValueError("Bounded local provenance references are required")
        if value["relationship_class"] not in {"PUBLIC_PROFESSIONAL", "UNCONFIRMED_MATCH"}:
            if not evidence or value.get("source") not in {"LINKEDIN_CSV", "GMAIL_PROFESSIONAL", "USER_CONFIRMED"}: raise ValueError("A private relationship requires explicit source evidence")
            if value["relationship_class"] != "LINKEDIN_CONNECTION" and value.get("relationship_confirmed") is not True: raise ValueError("Observed identity alone is not a confirmed relationship")
        value.setdefault("current_employer_verified", False)
        if type(value["current_employer_verified"]) is not bool: raise ValueError("Current employer verification must be explicit")
        if value["current_employer_verified"]:
            if not value.get("source_url", "").startswith("https://") or not value.get("checked_at"): raise ValueError("Current employment requires a dated source")
            parse_date(value["checked_at"])
        domain = value.get("employer_domain")
        if domain and (not isinstance(domain, str) or not re.fullmatch(r"[a-z0-9.-]+\.[a-z]{2,}", domain)): raise ValueError("Use the verified employer domain")
        value.setdefault("relevance", "REQUIRES_REVIEW"); value.setdefault("email", None)
        value["updated_at"] = self.now()
        with self._lock, self._db() as db:
            old = self._get(db, "contact", profile_id+":"+value["id"])
            if old and value["relationship_class"] == "PUBLIC_PROFESSIONAL":
                for key in ("relationship_class", "relationship_confirmed", "evidence_refs", "source", "hunter_result_id", "email", "email_status"):
                    if key in old: value[key] = old[key]
            self._put(db, "contact", profile_id+":"+value["id"], value)
        return value
    def contact(self, contact_id, profile_id="private"):
        with self._db() as db: value = self._get(db, "contact", profile_id+":"+str(contact_id))
        if value is None: raise KeyError("Unknown contact")
        return value
    def contacts(self, profile_id="private"):
        return [row for row in self._all("contact") if row["profile_id"] == profile_id]
    def add_interaction(self, contact_id, interaction, profile_id="private"):
        self.contact(contact_id, profile_id); value = dict(interaction); identifier(value["id"])
        if value.get("source") not in {"GMAIL_PROFESSIONAL", "USER_CONFIRMED", "LINKEDIN_CSV", "SYNTHETIC"} or not value.get("evidence_ref"): raise ValueError("Professional interaction provenance is required")
        parse_date(value["occurred_at"])
        if type(value.get("confirmed")) is not bool: raise ValueError("Interaction confirmation must be explicit")
        value.update(contact_id=contact_id, profile_id=profile_id)
        with self._db() as db:
            old = self._get(db, "interaction", value["id"])
            if old and old != value: raise ValueError("An existing interaction cannot change identity or provenance")
            self._put(db, "interaction", value["id"], value)
        return value
    def attach_hunter_result(self, contact_id, result, profile_id="private"):
        contact = self.contact(contact_id, profile_id)
        if not isinstance(result, dict) or not result.get("result_id"): raise ValueError("A committed Hunter result reference is required")
        with self._db() as db:
            self._put(db, "hunter_result", result["result_id"], result)
            contact.update(hunter_result_id=result["result_id"], email=result.get("email"), email_status=result.get("verification_status", result.get("status", "UNKNOWN")))
            self._put(db, "contact", profile_id+":"+contact_id, contact)
        return contact
    def _import_public(self, company_id, profile_id):
        if not self.research: return
        for item in self.research.contact_proposals(company_id):
            if item.get("source_role_verified") is not True: continue
            source = item.get("source_url", "")
            self.upsert_contact({"id": item["id"], "name": item["name"], "company_id": company_id, "role": item["role"],
                "employer_domain": (urlsplit(source).hostname or "").removeprefix("www."), "current_employer_verified": True,
                "source_url": source, "checked_at": item.get("observed_at"), "relationship_class": "PUBLIC_PROFESSIONAL", "source": "PUBLIC_RESEARCH",
                "relevance": item.get("relevance", "REQUIRES_REVIEW"), "evidence_refs": [item["id"]], "source_excerpt": item.get("source_excerpt"), "nasiko": item.get("nasiko")}, profile_id)
    def _graph(self, profile_id):
        profile = self.v2.profile(profile_id)
        if profile_id not in self._memories: self._memories[profile_id] = ReferralMemory(self.directory / (digest(profile_id)[:20]+".rl"), self.memory_mode)
        graph = self._memories[profile_id]
        graph.sync_snapshot({"candidate": profile, "jobs": self.v2.jobs(), "contacts": self.contacts(profile_id),
            "interactions": [x for x in self._all("interaction") if x["profile_id"] == profile_id], "referrals": self.runs(profile_id),
            "applications": [x for x in self.v2.runs() if x.get("profile_id") == profile_id and x.get("applied_at")]})
        return graph
    def rank_contacts(self, job_id, profile_id="private"):
        job = self.v2.job(job_id)
        with self._lock:
            self._import_public(job["company_id"], profile_id); graph = self._graph(profile_id)
            contacts = graph.contacts_for_job(profile_id, job_id)
            interactions = [x for x in self._all("interaction") if x["profile_id"] == profile_id]
            output = []
            for contact in contacts:
                checked = parse_date(contact["checked_at"])
                if not self.clock()-timedelta(days=90) <= checked <= self.clock()+timedelta(minutes=5): continue
                relationship = contact["graph_relationship"]
                score, reasons = (45, ["Confirmed professional relationship"]) if relationship == "KNOWN" else (25, ["Imported first-degree connection; relationship strength is unknown"]) if relationship == "CONNECTED" else (0, ["Public professional; no established relationship"])
                relevance = contact.get("relevance", "")
                if relevance in {"TEAM", "ENGINEERING", "COMPANY_ENGINEERING"}: score += 25; reasons.append("Engineering relevance supported by the source")
                elif relevance == "RECRUITING": score += 15; reasons.append("Recruiting role; recommend a recruiting inquiry, not an assumed employee referral")
                elif relevance == "LOW": reasons.append("Low role relevance; not recommended for targeted lookup")
                score += 10; reasons.append("Current employer evidence checked within 90 days")
                shared = graph.shared_background(profile_id, contact["id"])
                if shared: score += 10; reasons.append("Documented shared professional background")
                prior = [x for x in interactions if x["contact_id"] == contact["id"] and x.get("confirmed")]
                if any(self.clock()-timedelta(days=180) <= parse_date(x["occurred_at"]) <= self.clock() for x in prior): score += 10; reasons.append("A professional message was observed within 180 days; identity and relationship confidence remain separate")
                if contact.get("email"): score += 3; reasons.append("Private email result available; its status determines deliverability confidence")
                previous = [x for x in self.runs(profile_id) if x.get("contact_id") == contact["id"] and x.get("outreach_sent_at") and x["job_id"] == job_id]
                if previous: score = 0; reasons.append("Equivalent opportunity already contacted; duplicate outreach blocked")
                kind = "referral" if relationship == "KNOWN" and contact.get("relationship_class") != "RECRUITER_RELATIONSHIP" else "recruiter_intro" if relevance == "RECRUITING" or contact.get("relationship_class") == "RECRUITER_RELATIONSHIP" else "professional_intro"
                output.append({**contact, "priority_score": min(100, score), "score_meaning": "Explainable priority, not referral probability", "reasons": reasons, "shared_background": shared,
                    "recommended_outreach": kind, "recommended": score >= 30 and relevance != "LOW" and not previous})
            output.sort(key=lambda x: (-x["priority_score"], x["id"]))
            return {"job_id": job_id, "contacts": output, "memory": graph.stats(), "network_calls": 0}

    def create(self, job_id, profile_id="private", contact_id=None, preparation_run_id=None, wait_hours=48, *, synthetic=False, demo_wait_seconds=None, demo_followup_seconds=None, hunter_lookup=False):
        profile, job = self.v2.profile(profile_id), self.v2.job(job_id)
        if synthetic is not (profile.get("kind") == "synthetic"): raise ValueError("Synthetic lifecycle must use the synthetic profile explicitly")
        if type(wait_hours) is not int or wait_hours not in {48, 72}: raise ValueError("Choose a 48 or 72 hour referral wait")
        if type(hunter_lookup) is not bool: raise ValueError("Hunter lookup selection must be explicit")
        seconds, followup = wait_hours*3600, 7*86400
        for value in (demo_wait_seconds, demo_followup_seconds):
            if value is not None and (not synthetic or type(value) not in {int, float} or not math.isfinite(value) or not 0 < value <= 86400): raise ValueError("Accelerated timers require a labeled synthetic lifecycle")
        if demo_wait_seconds is not None: seconds = demo_wait_seconds
        if demo_followup_seconds is not None: followup = demo_followup_seconds
        contact = self.contact(contact_id, profile_id)
        if contact["company_id"] != job["company_id"]: raise ValueError("Contact and opportunity company must agree")
        if not any(c["id"] == contact_id and c["recommended"] for c in self.rank_contacts(job_id, profile_id)["contacts"]): raise ValueError("A current, relevant professional contact is required")
        if preparation_run_id:
            prep = self.v2.run(preparation_run_id)
            if prep.get("profile_id") != profile_id or prep.get("job_id") != job_id: raise ValueError("Preparation belongs to another opportunity/profile")
        identity = uuid4().hex
        value = {"id": identity, "workflow_id": "cf-referral-"+identity, "profile_id": profile_id, "job_id": job_id, "contact_id": contact_id,
            "preparation_run_id": preparation_run_id, "status": "OPPORTUNITY_IDENTIFIED", "version": 1, "synthetic": synthetic,
            "communication_mode": "SIMULATED" if synthetic else "MANUAL", "wait_seconds": seconds, "followup_seconds": followup,
            "deadline": None, "deadline_kind": None, "stage_refs": {}, "created_at": self.now(), "hunter_lookup": hunter_lookup,
            "outreach_sent_at": None, "referral_status": "NOT_SENT", "followup_status": "NOT_STARTED", "scheduled": False, "reassessment_id": None, "error_code": None}
        with self._lock, self._db() as db:
            self._put(db, "run", identity, value); self._audit(db, identity, "opportunity_identified", {"synthetic": synthetic})
        return value
    def run(self, run_id):
        with self._db() as db: value = self._get(db, "run", identifier(run_id))
        if value is None: raise KeyError("Unknown referral lifecycle")
        return value
    def runs(self, profile_id=None): return [r for r in self._all("run") if profile_id is None or r["profile_id"] == profile_id]
    def mark_scheduled(self, run_id):
        with self._db() as db:
            run = self._get(db, "run", run_id); run["scheduled"] = True; self._put(db, "run", run_id, run)
    def _envelope(self, run, ref=None, error=None):
        return {"run_id": run["id"], "ok": error is None, "status": run["status"], "result_ref": ref, "error_code": error,
            "deadline": run.get("deadline"), "deadline_kind": run.get("deadline_kind"), "terminal": run["status"] in TERMINAL}

    def _assessment(self, run, job):
        profile = self.v2.profile(run["profile_id"]); policy = self.v2.policy(job["company_id"])
        with self.v2.store.connect() as db: history = self.v2._history(db, profile)
        if policy.get("mode") == "FIXTURE" and not run["synthetic"]: policy = {**policy, "status": "UNKNOWN"}
        eligibility = evaluate_policy(profile, job, policy, history, [], self.clock())
        prep = self.v2.run(run["preparation_run_id"]) if run.get("preparation_run_id") else None
        if prep and not run["synthetic"]:
            # V2 rereads current policy/history/job and validates any scoped
            # uncertainty acknowledgment. Never override a fresh hard restriction.
            current = self.v2._assessment({**prep, "referral_status": run["referral_status"]})
            baseline = current["strategy"]
            if eligibility["status"] == "INELIGIBLE": baseline = "HOLD"
            else: eligibility = current["eligibility"]
        else: baseline = "HOLD" if eligibility["status"] == "INELIGIBLE" else "NEEDS_REVIEW" if eligibility["status"] != "ELIGIBLE" else "APPLY_FIRST"
        closed = job.get("active") is False or job.get("verification_status") == "CLOSED" or (job.get("deadline") and parse_date(job["deadline"]) <= self.clock())
        if closed: baseline = "SKIP"
        elif baseline not in {"HOLD", "SKIP"} and not (job.get("open_verified") is True or (run["synthetic"] and job.get("mode") == "FIXTURE")): baseline = "NEEDS_REVIEW"
        required = policy.get("status") == "VERIFIED" and policy.get("referral_before_apply") is True
        if baseline in {"APPLY_FIRST", "REFERRAL_FIRST"}:
            if required and run["referral_status"] != "RECEIVED": baseline = "HOLD" if run["referral_status"] in {"DECLINED", "TIMEOUT"} else "REFERRAL_FIRST"
            elif run["referral_status"] in {"RECEIVED", "DECLINED", "TIMEOUT"}: baseline = "APPLY_FIRST"
            else:
                urgent = bool(job.get("deadline") and parse_date(job["deadline"]) < self.clock()+timedelta(seconds=run["wait_seconds"]))
                baseline = "APPLY_FIRST" if urgent and not required else "REFERRAL_FIRST"
        return {"strategy": baseline, "eligibility": eligibility, "referral_required_by_verified_policy": required, "wait_preference": "USER_SELECTED", "closed": bool(closed), "checked_at": self.now(),
            "next_options": ["Review and apply manually", "Review another contact", "Explicitly extend wait", "Close opportunity"] if run["referral_status"] in {"DECLINED", "TIMEOUT"} else []}
    def _scope(self, run):
        contact = self.contact(run["contact_id"], run["profile_id"]); job, profile = self.v2.job(run["job_id"]), self.v2.profile(run["profile_id"])
        return digest({"job": job.get("content_hash", job), "profile": profile.get("content_hash", profile), "contact": {k: contact.get(k) for k in ("id", "name", "company_id", "role", "email", "relationship_class", "evidence_refs")}})
    def _free_recheck(self, job):
        ats, board, post = ats_identity(job["application_url"])
        company = {"id":job["company_id"], "name":job["company"], "ats":ats, "board_id":board}
        for attempt in range(2):
            try:
                rows = self.v2.discovery._ats_jobs(company, 1, None, post)
                if not rows: raise ValueError("EMPLOYER_RECHECK_INCOMPLETE")
                return {**rows[0], "provenance":job.get("provenance", [])+rows[0].get("provenance", [])}
            except DiscoveryError as exc:
                if exc.code == "SOURCE_NOT_FOUND": return {**job,"active":False,"verification_status":"CLOSED","open_verified":False,"retrieved_at":self.now()}
                if not exc.retryable or attempt: raise
    def _stage(self, run, stage):
        job = self.v2.job(run["job_id"])
        if stage == "research": return self.research.company_context(job["company_id"]) if self.research and job.get("mode") != "FIXTURE" else {"policy": self.v2.policy(job["company_id"]), "source": "EXISTING_LOCAL_POLICY", "model_calls": 0}
        if stage == "contacts": return self.rank_contacts(run["job_id"], run["profile_id"])
        if stage == "hunter":
            contact = self.contact(run["contact_id"], run["profile_id"])
            if contact.get("hunter_result_id"):
                with self._db() as db: return self._get(db, "hunter_result", contact["hunter_result_id"])
            if not run["hunter_lookup"]: return {"status": "NOT_REQUESTED", "credit_use": 0}
            if not self.hunter: raise ValueError("HUNTER_UNAVAILABLE")
            if contact.get("relevance") == "COMPANY_ENGINEERING": contact = {**contact, "relevance": "ENGINEERING"}
            result = _call(self.hunter.find_email(contact, run_id=run["id"]))
            if not result.get("result_id"): raise ValueError("HUNTER_RESULT_UNAVAILABLE")
            self.attach_hunter_result(run["contact_id"], result, run["profile_id"]); return result
        if stage == "strategy": return self._assessment(run, job)
        if stage == "materials":
            if not run.get("preparation_run_id"): return {"status": "PREPARATION_NOT_LINKED", "model_calls": 0}
            prep = self.v2.run(run["preparation_run_id"])
            return {"preparation_run_id": prep["id"], "material_ref": prep.get("stages", {}).get("tailor_resume", {}).get("result_ref"), "model_calls": 0}
        if stage == "draft":
            profile = self.v2.profile(run["profile_id"]); contact = self.contact(run["contact_id"], run["profile_id"])
            selected = self.v2._select_evidence(profile, job)["evidence"][:2]
            if not selected: raise ValueError("VERIFIED_EVIDENCE_REQUIRED")
            claims = [{"id": e["id"], "claim": _redact(e["claim"], profile)} for e in selected]
            known = contact["relationship_class"] in {"KNOWN_REFERRAL", "CONFIRMED_INTERACTION"}
            kind = "referral" if known else "recruiter_intro" if contact["relationship_class"] == "RECRUITER_RELATIONSHIP" or contact.get("relevance") == "RECRUITING" else "professional_intro"
            greeting = "Hi " + contact["name"].split()[0] + ","
            ask = "If this background fits the team, would you feel comfortable advising whether a referral is appropriate?" if known else "Would you be open to sharing advice about the role or pointing me toward the relevant recruiting team?"
            body = greeting+"\n\nI'm interested in the "+job["title"]+" role at "+job["company"]+".\n\nRelevant experience:\n"+"\n".join("- "+e["claim"] for e in claims)+"\n\n"+ask
            linkedin = greeting+" I'm interested in engineering opportunities at "+job["company"]+". I'd appreciate connecting and learning about the team."
            if len(linkedin) > 300: linkedin = "Hello, I'd appreciate connecting and learning about your engineering team."
            return {"kind": kind, "body": body, "linkedin": linkedin, "claims": claims, "scope_hash": self._scope(run), "send_status": "UNSENT", "relationship_assumed": False, "model_calls": 0}
        if stage == "reassess":
            if run["synthetic"] and job.get("mode") == "FIXTURE": refreshed = job
            elif self.verifier: refreshed = _call(self.verifier(job))
            elif ats_identity(job.get("application_url", "")): refreshed = self._free_recheck(job)
            else: refreshed = {**job, "open_verified": False, "verification_status": "NEEDS_RECHECK", "verification_reason": "Free employer verifier unavailable; paid unattended retrieval is disabled."}
            if not isinstance(refreshed, dict): raise ValueError("EMPLOYER_RECHECK_FAILED")
            if refreshed != job: refreshed = self.v2.import_job({**job, **refreshed, "id": job["id"]})
            return {"availability": {k: refreshed.get(k) for k in ("verification_status", "open_verified", "retrieved_at", "deadline")}, **self._assessment(run, refreshed)}
        raise ValueError("Unknown referral activity")
    def run_activity(self, run_id, stage):
        if stage == "state": return self._envelope(self.run(run_id))
        if stage not in {*STAGES, "reassess"}: raise ValueError("Unknown referral activity")
        with self._lock:
            run = self.run(run_id); key = run.get("reassessment_id") if stage == "reassess" else "initial-v1"
            if stage == "reassess" and not key: return self._envelope(run)
            with self._db() as db: cached = db.execute("SELECT result_ref,data FROM activity_cache WHERE run_id=? AND stage=? AND input_hash=?", (run_id, stage, key)).fetchone()
            if cached:
                with self._db() as db: db.execute("INSERT INTO attempts(run_id,stage,pid,at,result_ref,reused,error_code) VALUES(?,?,?,?,?,1,NULL)", (run_id, stage, os.getpid(), self.now(), cached[0]))
                return self._envelope(run, cached[0])
            try: data = self._stage(run, stage)
            except Exception as exc:
                code = str(exc) if isinstance(exc, ValueError) and str(exc) in ACTIVITY_ERRORS else "PROVIDER_OR_INPUT_REVIEW_REQUIRED"
                with self._db() as db:
                    run.update(status="BLOCKED", error_code=code, blocked_stage=stage); self._put(db, "run", run_id, run)
                    db.execute("INSERT INTO attempts(run_id,stage,pid,at,reused,error_code) VALUES(?,?,?,?,0,?)", (run_id, stage, os.getpid(), self.now(), code))
                return self._envelope(run, error=code)
            ref = "ref-art-"+uuid4().hex
            with self._db() as db:
                db.execute("INSERT INTO activity_cache VALUES(?,?,?,?,?)", (run_id, stage, key, ref, json.dumps(data)))
                run = self._get(db, "run", run_id); run["stage_refs"][stage] = ref; run.update(error_code=None, blocked_stage=None)
                phase = {"research": "RESEARCH_COMPLETE", "contacts": "CONTACTS_IDENTIFIED", "hunter": "CONTACTS_IDENTIFIED", "strategy": "STRATEGY_READY", "materials": "MATERIALS_READY", "draft": "AWAITING_OUTREACH_REVIEW"}
                if stage in phase: run["status"] = phase[stage]
                if stage in {"strategy", "reassess"}: run["strategy"] = data["strategy"]
                if stage == "draft": run.update(draft_hash=digest(data), draft_scope=data["scope_hash"])
                if stage == "reassess":
                    run["status"] = "CLOSED" if data["closed"] else "READY_TO_APPLY" if data["strategy"] == "APPLY_FIRST" else data["strategy"]
                    run.update(deadline=None, deadline_kind=None)
                    if data["closed"]:
                        self._sync_linked_event(run, "job_closed", {"source":"EMPLOYER_RECHECK"}, ref)
                        run["followup_status"] = "CANCELLED"
                self._put(db, "run", run_id, run); self._audit(db, run_id, stage+"_completed", {"result_ref": ref, "status": run["status"]})
                db.execute("INSERT INTO attempts(run_id,stage,pid,at,result_ref,reused,error_code) VALUES(?,?,?,?,?,0,NULL)", (run_id, stage, os.getpid(), self.now(), ref))
            return self._envelope(run, ref)

    def persist_event(self, run_id, name, payload=None):
        if name not in EVENTS: raise ValueError("Unsupported referral event")
        self.run(run_id); payload = json.loads(json.dumps(payload or {})); event_id = identifier(payload.get("id") or uuid4().hex)
        key = digest([run_id, event_id])
        with self._db() as db:
            old = db.execute("SELECT id,payload,name FROM events WHERE id=?", (key,)).fetchone()
            if old and (json.loads(old["payload"]) != payload or old["name"] != name): raise ValueError("Event identifier was reused with different contents")
            db.execute("INSERT OR IGNORE INTO events(id,run_id,name,payload) VALUES(?,?,?,?)", (key, run_id, name, json.dumps(payload)))
        return key
    def pending_events(self, run_id=None):
        with self._db() as db:
            return [dict(r) for r in db.execute("SELECT id,run_id FROM events WHERE delivered=0"+(" AND run_id=?" if run_id else "")+" ORDER BY seq", (run_id,) if run_id else ())]
    def delivered(self, event_ref):
        with self._db() as db: db.execute("UPDATE events SET delivered=1 WHERE id=?", (event_ref,))
    def apply_event(self, run_id, event_ref):
        with self._lock, self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            event = db.execute("SELECT * FROM events WHERE id=? AND run_id=?", (identifier(event_ref), run_id)).fetchone()
            if not event: raise ValueError("Event does not belong to this lifecycle")
            if event["processed"]: return json.loads(event["result"])
            run = self._get(db, "run", run_id); body, name = json.loads(event["payload"]), event["name"]
            # INTERVIEWING ends the referral orchestration, but the local
            # application tracker still accepts an explicitly confirmed final
            # outcome. Never restart activities or create another timer here.
            tracked_outcome = run["status"] == "INTERVIEWING" and name in {"response", "close", "job_closed"}
            if run["status"] in TERMINAL and not tracked_outcome: result = self._envelope(run)
            else:
                try:
                    self._apply(db, run, name, body, event_ref); self._put(db, "run", run_id, run)
                    self._audit(db, run_id, name, {"event_ref": event_ref, "status": run["status"], "synthetic": run["synthetic"]}); result = self._envelope(run)
                except ValueError as exc:
                    code = str(exc) if re.fullmatch(r"[A-Z_]{1,70}", str(exc)) else "EVENT_REVIEW_REQUIRED"
                    result = self._envelope(run, error=code)
            db.execute("UPDATE events SET processed=1,result=? WHERE id=?", (json.dumps(result), event_ref)); return result
    def _sync_linked_event(self, run, name, body, event_ref):
        """Idempotent bridge to the existing private preparation domain.

        Synthetic lifecycle events never update a real preparation. Separate
        SQLite transactions are safe to retry because both domains retain the
        stable event identity. The existing V2 mail outbox wakes its workflow.
        """
        preparation = run.get("preparation_run_id")
        if run["synthetic"] or not preparation: return
        prep = self.v2.run(preparation)
        if prep.get("profile_id") != run["profile_id"] or prep.get("job_id") != run["job_id"]: raise ValueError("LINKED_PREPARATION_SCOPE_CHANGED")
        identity = "referral-lifecycle-"+event_ref
        kind = None
        if name == "referral_response" and body["outcome"] == "RECEIVED": kind = "REFERRAL_RESPONSE"
        elif name == "response": kind = {"REPLIED":"RECRUITER_RESPONSE", "INTERVIEWING":"INTERVIEW", "REJECTED":"REJECTION", "OFFER":"OFFER"}[body["outcome"]]
        if kind:
            self.v2.record_mail_events([{"id": identity, "run_id": preparation, "type": kind, "source": "USER_CONFIRMED_REFERRAL_LIFECYCLE", "timestamp": self.now()}])
            return
        if name not in {"referral_response", "close", "job_closed"}: return
        # Legacy V2's generic referral-response event means RECEIVED. Preserve
        # a declined outcome explicitly instead of mislabeling it as success.
        with self.v2._lock, self.v2.store.transaction() as db:
            if self.v2.store.get(db, "referral_lifecycle_event", identity): return
            prep = self.v2.store.get(db, "run", preparation)
            if name == "referral_response": prep["referral_status"] = "DECLINED"
            else:
                prep["followup_status"] = "CANCELLED"
                if prep["status"] not in {"INTERVIEWING", "REJECTED", "OFFER"}: prep["status"] = "CLOSED"
            self.v2.store.put(db, "run", preparation, prep)
            self.v2.store.put(db, "referral_lifecycle_event", identity, {"id":identity,"event":name,"referral_run_id":run["id"]})
            self.v2._audit(db, preparation, "linked_referral_"+name, {"event_id":identity,"source":"EMPLOYER_RECHECK" if body.get("source")=="EMPLOYER_RECHECK" else "USER_CONFIRMED"})
    def _apply(self, db, run, name, body, event_ref):
        confirmed = body.get("confirmed") is True
        if name == "draft_reviewed":
            if run["status"] != "AWAITING_OUTREACH_REVIEW" or not confirmed or type(body.get("version")) is not int or body["version"] != run["version"] or body.get("draft_hash") != run.get("draft_hash") or self._scope(run) != run.get("draft_scope"): raise ValueError("CURRENT_DRAFT_REVIEW_REQUIRED")
            run.update(status="AWAITING_OUTREACH_CONFIRMATION", reviewed_version=run["version"], reviewed_hash=run["draft_hash"])
        elif name == "outreach_sent":
            if not confirmed or run["status"] != "AWAITING_OUTREACH_CONFIRMATION" or run.get("reviewed_hash") != run.get("draft_hash") or self._scope(run) != run.get("draft_scope"): raise ValueError("CONFIRMED_REVIEWED_OUTREACH_REQUIRED")
            if body.get("channel") not in {"EMAIL", "LINKEDIN", "OTHER_PROFESSIONAL"}: raise ValueError("COMMUNICATION_CHANNEL_REQUIRED")
            if bool(body.get("simulated")) != run["synthetic"]: raise ValueError("SYNTHETIC_LABEL_MISMATCH")
            job = self.v2.job(run["job_id"])
            identity = canonical_url(job["application_url"]) if job.get("application_url") else [job["company_id"], job["requisition_id"]]
            key = digest([run["profile_id"], run["contact_id"], identity])
            if db.execute("SELECT run_id FROM outreach_keys WHERE key=?", (key,)).fetchone(): raise ValueError("EQUIVALENT_OUTREACH_ALREADY_CONFIRMED")
            now = self.now(); db.execute("INSERT INTO outreach_keys VALUES(?,?,?)", (key, run["id"], now))
            run.update(outreach_sent_at=now, outreach_channel=body["channel"], status="WAITING_FOR_REFERRAL", referral_status="WAITING", deadline=(self.clock()+timedelta(seconds=run["wait_seconds"])).isoformat(), deadline_kind="REFERRAL")
        elif name == "referral_response":
            if not run.get("outreach_sent_at") or body.get("outcome") not in {"RECEIVED", "DECLINED"} or not confirmed: raise ValueError("MATCHED_REFERRAL_RESPONSE_REQUIRED")
            self._sync_linked_event(run, name, body, event_ref)
            run.update(referral_status=body["outcome"], status="REASSESSING", deadline=None, deadline_kind=None, reassessment_id=event_ref)
        elif name == "application_confirmed":
            if not confirmed or run["status"] != "READY_TO_APPLY": raise ValueError("READY_MANUAL_APPLICATION_CONFIRMATION_REQUIRED")
            if bool(body.get("simulated")) != run["synthetic"]: raise ValueError("SYNTHETIC_LABEL_MISMATCH")
            if not run["synthetic"]:
                if not run.get("preparation_run_id"): raise ValueError("APPROVED_PREPARATION_REQUIRED")
                prep = self.v2.run(run["preparation_run_id"]); self.v2.mark_applied(prep["id"], body.get("preparation_version"), confirmation=True)
            run.update(applied_at=self.now(), status="WAITING_FOR_RESPONSE", followup_status="WAITING", deadline=(self.clock()+timedelta(seconds=run["followup_seconds"])).isoformat(), deadline_kind="FOLLOWUP")
        elif name == "response":
            outcome = body.get("outcome")
            if run["status"] == "INTERVIEWING" and outcome not in {"REJECTED", "OFFER"}: raise ValueError("FINAL_INTERVIEW_OUTCOME_REQUIRED")
            if not run.get("applied_at") or outcome not in {"REPLIED", "INTERVIEWING", "REJECTED", "OFFER"} or not confirmed: raise ValueError("MATCHED_APPLICATION_RESPONSE_REQUIRED")
            self._sync_linked_event(run, name, body, event_ref)
            run.update(status=outcome if outcome != "REPLIED" else "RESPONSE_RECEIVED", response_received=True, followup_status="CANCELLED", deadline=None, deadline_kind=None)
        elif name == "wait_longer":
            if not confirmed or not run.get("outreach_sent_at") or run.get("applied_at") or run.get("referral_status") not in {"WAITING", "TIMEOUT"} or body.get("hours") not in {48, 72}: raise ValueError("EXPLICIT_WAIT_EXTENSION_REQUIRED")
            run.update(status="WAITING_FOR_REFERRAL", referral_status="WAITING", deadline=(self.clock()+timedelta(hours=body["hours"])).isoformat(), deadline_kind="REFERRAL")
        elif name in {"job_closed", "close"}:
            if not confirmed: raise ValueError("EXPLICIT_CLOSURE_REQUIRED")
            self._sync_linked_event(run, name, body, event_ref)
            run.update(status="CLOSED", deadline=None, deadline_kind=None, followup_status="CANCELLED", closed_reason=name.upper())
        elif name == "resume":
            if not confirmed: raise ValueError("EXPLICIT_RESUME_REQUIRED")
            if run.get("blocked_stage") in STAGES: run.update(status="PREPARING", error_code=None)
            else: run.update(status="REASSESSING", reassessment_id=event_ref, error_code=None)
    def timeout(self, run_id, deadline):
        with self._lock, self._db() as db:
            db.execute("BEGIN IMMEDIATE"); run = self._get(db, "run", run_id)
            if run.get("deadline") != deadline or not deadline or parse_date(deadline) > self.clock(): return self._envelope(run)
            kind = run["deadline_kind"]; run.update(deadline=None, deadline_kind=None)
            if kind == "REFERRAL": run.update(referral_status="TIMEOUT", status="REASSESSING", reassessment_id="timeout-"+digest(deadline)[:32])
            elif kind == "FOLLOWUP" and not run.get("response_received"): run.update(status="FOLLOWUP_DUE", followup_status="DUE")
            self._put(db, "run", run_id, run); self._audit(db, run_id, kind.lower()+"_timeout"); return self._envelope(run)
    def detail(self, run_id):
        run = self.run(run_id)
        with self._db() as db:
            artifacts = {stage: json.loads(db.execute("SELECT data FROM activity_cache WHERE result_ref=?", (ref,)).fetchone()[0]) for stage, ref in run["stage_refs"].items()}
            attempts = [dict(r) for r in db.execute("SELECT stage,pid,at,result_ref,reused,error_code FROM attempts WHERE run_id=? ORDER BY seq", (run_id,))]
            timeline = [dict(r) for r in db.execute("SELECT event,at,data FROM audit WHERE run_id=? ORDER BY seq", (run_id,))]
            counts = {"events_received": db.execute("SELECT count(*) FROM events WHERE run_id=?", (run_id,)).fetchone()[0], "events_processed": db.execute("SELECT count(*) FROM events WHERE run_id=? AND processed=1", (run_id,)).fetchone()[0]}
        return {"run": run, "artifacts": artifacts, "attempts": attempts, "timeline": timeline, "event_counts": counts, "contact": self.contact(run["contact_id"], run["profile_id"]), "job": self.v2.job(run["job_id"]), "sending_enabled": False}
    def close(self):
        for graph in self._memories.values(): graph.close()
        self._memories.clear()
