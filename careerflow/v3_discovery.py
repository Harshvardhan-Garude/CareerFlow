"""Bounded V3 discovery checkpoints and local, evidence-based shortlisting.

No model client is called here. Candidate data and provider documents stay in
the local database; native workflows receive opaque references and counters.
"""
from __future__ import annotations

import asyncio
from contextlib import contextmanager
from datetime import datetime, timezone, timedelta
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import threading
import time
from urllib.parse import urlsplit
from uuid import uuid4

from .providers import mentioned_skills
from .v2_discovery import canonical_url, company_key, deduplicate, ats_identity


UTC = timezone.utc
STAGES = ("plan", "company", "job", "finalize")
ATS_PROVIDERS = {"greenhouse", "ashby", "lever", "lever-eu"}
TARGET_TITLE = re.compile(r"\b(?:software|backend|back.end|full.stack|machine.learning|applied.ai|forward.deployed|data|platform|infrastructure|customer|integration|ai|ml)\b.{0,24}\b(?:engineer|developer)\b|\b(?:engineer|developer)\b.{0,24}\b(?:backend|full.stack|machine.learning|applied.ai|platform|data)\b", re.I)
EXCLUDED_TITLE = re.compile(r"\b(?:staff|principal|distinguished|director|head|chief|vp|vice president|intern|internship)\b", re.I)
OUTSIDE_US = re.compile(r"\b(?:india|bengaluru|bangalore|hyderabad|pune|london|united kingdom|uk|canada|toronto|vancouver|montreal|germany|berlin|france|paris|singapore|australia|sydney|ireland|dublin|poland|warsaw|brazil|mexico|israel|tel aviv|japan|tokyo|china|beijing|netherlands|amsterdam|spain|madrid|portugal|lisbon)\b", re.I)
US_LOCATION = re.compile(r"\b(?:united states|usa|u\.s\.|us|new york|san francisco|san jose|palo alto|mountain view|menlo park|redwood city|seattle|bellevue|redmond|boston|austin|dallas|houston|denver|boulder|chicago|atlanta|los angeles|san diego|washington|arlington|reston|raleigh|durham|pittsburgh|philadelphia|phoenix|tempe|salt lake|miami|nashville|columbus|minneapolis|portland|california|massachusetts|texas|colorado|virginia|north carolina)\b|,\s*(?:CA|NY|WA|MA|TX|CO|VA|NC|IL|GA|PA|AZ|UT|FL|OR|OH|MN|NJ|MD|CT|TN)\b", re.I)


def _stamp(clock=None):
    return (clock() if clock else datetime.now(UTC)).astimezone(UTC).isoformat()


def _hash(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _date(value):
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return parsed.replace(tzinfo=UTC) if parsed.tzinfo is None else parsed.astimezone(UTC)
    except ValueError:
        return None


def _skill(value):
    value = re.sub(r"[^a-z0-9]+", " ", str(value).casefold()).strip()
    return {"rest api": "apis", "rest apis": "apis", "api integrations": "apis", "api": "apis",
            "postgres": "postgresql", "ml": "machine learning", "golang": "go",
            "fullstack": "full stack", "distributed systems": "distributed systems"}.get(value, value)


def deterministic_fit(job, profile, now=None):
    """Explainable ranking, not a hiring probability or policy eligibility."""
    now = now or datetime.now(UTC)
    title, description = str(job.get("title", "")), str(job.get("description", ""))
    evidence = [e for e in profile.get("evidence", []) if e.get("verified") is True]
    evidence_skills = {e["id"]: {_skill(s) for s in e.get("skills", []) + mentioned_skills(e.get("claim", ""))}
                       for e in evidence if e.get("id")}
    candidate_skills = set().union(*evidence_skills.values()) if evidence_skills else set()
    required = {_skill(s) for s in job.get("requirements", [])}
    described = {_skill(s) for s in mentioned_skills(description)}
    wanted = required or described
    matched = sorted(wanted & candidate_skills)
    missing = sorted(required - candidate_skills)
    ids = [eid for eid, skills in evidence_skills.items() if skills & wanted]
    reasons, gaps, exclusions = [], [], []
    role = bool(TARGET_TITLE.search(title))
    if role:
        reasons.append("The title matches a target engineering role family.")
    else:
        exclusions.append("Title is outside the target engineering role families.")
    if EXCLUDED_TITLE.search(title):
        exclusions.append("Title explicitly targets an internship or substantially higher seniority.")
    years = profile.get("years_experience")
    years = float(years) if type(years) in {int, float} and years >= 0 else None
    lower_bound = profile.get("years_experience_is_lower_bound") is True
    minimums = []
    for line in description.splitlines():
        if re.search(r"preferred|nice.to.have|bonus", line, re.I):
            continue
        if re.search(r"experience|engineering|develop|building|programming", line, re.I):
            minimums += [int(v) for v in re.findall(r"\b(\d{1,2})(?:\s*[-–]\s*\d{1,2})?\+?\s+years?\b", line, re.I)]
    minimum = max(minimums) if minimums else None
    gap = max(0, minimum - years) if minimum is not None and years is not None else None
    senior = bool(re.search(r"\b(?:senior|lead)\b|\b(?:iii|iv|v)\b", title, re.I))
    if gap is not None and gap > 2 and not lower_bound:
        exclusions.append("Explicit experience minimum exceeds verified experience by more than two years.")
    seniority = "REVIEW" if lower_bound and gap else "GAP" if gap and gap > 0 else "REVIEW" if senior or years is None or minimum is None else "ALIGNED"
    review_required = bool(minimum is not None and (years is None or lower_bound and gap))
    if minimum is not None and years is None:
        gaps.append("Candidate experience duration is not recorded; the explicit minimum cannot be confirmed.")
    if re.search(r"(?:active|current|existing|must (?:have|hold)).{0,35}(?:security clearance|top.secret|ts/sci)|(?:u\.?s\.? citizenship|us citizen).{0,25}(?:required|mandatory)", description, re.I):
        review_required = True
        gaps.append("The posting has an explicit clearance or citizenship prerequisite; no qualification is inferred.")
    if gap:
        gaps.append(f"Posting requests at least {minimum} years; the user-stated minimum of {years:g} years does not establish this higher requirement." if lower_bound
                    else f"Posting requests at least {minimum} years; profile records {years:g} years.")
    elif minimum is not None and years is not None:
        reasons.append(f"The user-stated minimum of {years:g} years meets the posting's {minimum}-year minimum." if lower_bound
                       else f"Recorded experience meets the stated {minimum}-year minimum.")
    elif minimum is None:
        gaps.append("No reliable numeric experience minimum was extracted; review the full description.")
    if senior and not (minimum is not None and years is not None and minimum <= years):
        gaps.append("Senior-level title requires review against the candidate's actual scope of work.")
    location = str(job.get("location", ""))
    if OUTSIDE_US.search(location) and not US_LOCATION.search(location):
        location_fit = "OUTSIDE_US"
        exclusions.append("Listed location is outside the current U.S. search scope.")
    elif US_LOCATION.search(location):
        location_fit = "US"
        reasons.append("The posting lists a U.S. location; relocation remains a manual decision.")
    else:
        location_fit = "REMOTE_UNSPECIFIED" if "remote" in location.casefold() else "UNKNOWN"
        gaps.append("U.S. work location or remote eligibility needs confirmation.")
    deadline = _date(job.get("deadline"))
    closed = job.get("active") is False or job.get("verification_status") == "CLOSED" or bool(deadline and deadline <= now)
    if closed:
        exclusions.append("The posting is closed, inactive or past its stated deadline.")
    urgency = "CLOSING_SOON" if deadline and now < deadline <= now + timedelta(days=7) else "DATED_DEADLINE" if deadline else "NO_VERIFIED_DEADLINE"
    if matched:
        reasons.append("Verified evidence supports: " + ", ".join(matched) + ".")
    if missing:
        gaps.append("Required skill evidence not found: " + ", ".join(missing) + ".")
    if not ids:
        exclusions.append("No verified candidate evidence supports the described technical skills.")
    overlap = len(matched) / max(1, len(wanted))
    score = round(30 * role + 40 * overlap + (15 if minimum is not None and years is not None and minimum <= years else 7)
                  + (10 if location_fit == "US" else 0) + (5 if len(ids) >= 2 else 0)
                  - min(20, (gap or 0) * 8) - (8 if seniority == "REVIEW" and senior else 0))
    score = max(0, min(100, score))
    return {"score": score, "reasons": reasons, "gaps": gaps, "filter_reasons": exclusions,
            "seniority_fit": seniority, "location_fit": location_fit, "matched_skills": matched,
            "evidence_ids": ids, "minimum_years": minimum, "experience_gap": gap, "urgency": urgency,
            "experience_basis": "USER_STATED_MINIMUM" if lower_bound else "RECORDED_DURATION" if years is not None else "UNKNOWN",
            "closed": closed, "review_required": review_required,
            "shortlist_candidate": not exclusions and not review_required and score >= 65 and location_fit == "US"}


class V3DiscoveryService:
    def __init__(self, v2_service, data_dir=None, source=None, clock=None):
        self.v2 = v2_service
        self.source = source or v2_service.discovery
        self.directory = Path(data_dir or (v2_service.data_dir / "v3-discovery"))
        self.directory.mkdir(parents=True, exist_ok=True)
        self.path = self.directory / "v3-discovery.sqlite3"
        self.clock = clock or (lambda: datetime.now(UTC))
        self._lock = threading.RLock()
        with self._db() as db:
            db.executescript("""
            CREATE TABLE IF NOT EXISTS batches(id TEXT PRIMARY KEY,workflow_id TEXT UNIQUE,status TEXT,data TEXT);
            CREATE TABLE IF NOT EXISTS units(id TEXT PRIMARY KEY,batch_id TEXT,kind TEXT,data TEXT);
            CREATE TABLE IF NOT EXISTS stages(batch_id TEXT,stage TEXT,unit_id TEXT,state TEXT,result_ref TEXT,error_code TEXT,
              PRIMARY KEY(batch_id,stage,unit_id));
            CREATE TABLE IF NOT EXISTS artifacts(ref TEXT PRIMARY KEY,data TEXT);
            CREATE TABLE IF NOT EXISTS catalog(identity TEXT PRIMARY KEY,job_id TEXT,first_seen TEXT,last_seen TEXT,first_batch_id TEXT);
            CREATE TABLE IF NOT EXISTS attempts(seq INTEGER PRIMARY KEY,batch_id TEXT,stage TEXT,unit_id TEXT,pid INTEGER,
              started_at TEXT,duration_ms REAL,status TEXT,error_code TEXT,result_ref TEXT,artifact_reused INTEGER);
            """)
            if "first_batch_id" not in {r[1] for r in db.execute("PRAGMA table_info(catalog)")}:
                db.execute("ALTER TABLE catalog ADD COLUMN first_batch_id TEXT")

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

    def _load(self, table, identity):
        with self._db() as db:
            row = db.execute(f"SELECT data FROM {table} WHERE id=?", (identity,)).fetchone()
        if not row:
            raise ValueError("Unknown V3 discovery record")
        return json.loads(row[0])

    def _save_batch(self, batch):
        with self._db() as db:
            db.execute("UPDATE batches SET status=?,data=? WHERE id=?", (batch["status"], json.dumps(batch), batch["id"]))

    def create_batch(self, company_ids, profile_id="private", per_company_limit=20, shortlist_limit=10):
        if not isinstance(company_ids, list) or not 1 <= len(company_ids) <= 12:
            raise ValueError("Select one to twelve configured companies per bounded batch")
        if type(per_company_limit) is not int or not 1 <= per_company_limit <= 30:
            raise ValueError("Per-company candidate limit must be between one and thirty")
        if type(shortlist_limit) is not int or not 1 <= shortlist_limit <= 20:
            raise ValueError("Shortlist limit must be between one and twenty")
        companies = {row["id"]: row for row in self.source.watchlist(True)}
        ids = list(dict.fromkeys(company_key(cid) for cid in company_ids))
        if any(cid not in companies for cid in ids):
            raise ValueError("Company must already exist in the configured watchlist")
        profile = self.v2.profile(profile_id)
        identity = uuid4().hex
        batch = {"id": identity, "workflow_id": "cf-v3-discovery-" + identity, "status": "CREATED",
                 "created_at": _stamp(self.clock), "profile_id": profile_id, "profile_kind": profile.get("kind", "private"),
                 "profile": profile, "per_company_limit": per_company_limit, "shortlist_limit": shortlist_limit,
                 "company_unit_ids": [], "counts": {}, "protocol_version": 3, "source_mode": "LIVE_FETCH_ON_START"}
        with self._db() as db:
            for cid in ids:
                unit = {"id": uuid4().hex, "batch_id": identity, "kind": "company", "company": companies[cid]}
                batch["company_unit_ids"].append(unit["id"])
                db.execute("INSERT INTO units VALUES(?,?,?,?)", (unit["id"], identity, "company", json.dumps(unit)))
            db.execute("INSERT INTO batches VALUES(?,?,?,?)", (identity, batch["workflow_id"], batch["status"], json.dumps(batch)))
        return self.batch(identity)

    def import_verified_batch(self, manifest, profile_id="private", shortlist_limit=10, source_manifest=None):
        """Checkpoint a reviewed, already-retrieved public manifest without I/O.

        Callers must provide normalized employer records. Search hits remain
        unverified; this method does not promote their availability labels.
        """
        if not isinstance(manifest, dict) or not isinstance(manifest.get("companies"), list):
            raise ValueError("A bounded company manifest is required")
        rows = manifest["companies"]
        captured = _date(manifest.get("captured_at"))
        if captured is None or captured > self.clock() + timedelta(minutes=5) or captured < self.clock() - timedelta(days=2):
            raise ValueError("The public manifest must have a recent explicit capture timestamp")
        by_company = {company_key(row["company_id"]): row for row in rows}
        for row in rows:
            if not isinstance(row.get("jobs", []), list) or len(row.get("jobs", [])) > 100:
                raise ValueError("An imported company may contain at most 100 captured jobs")
        batch = self.create_batch([row["company_id"] for row in rows], profile_id, 30, shortlist_limit)
        private_batch = self._load("batches", batch["id"])
        private_batch.update(source_mode="IMPORTED_PUBLIC_CAPTURE", source_manifest=manifest.get("source_manifest", {}),
                             research=manifest.get("research", {}), captured_at=manifest["captured_at"],
                             source_manifest_path=str(source_manifest) if source_manifest else None)
        self._save_batch(private_batch)
        units = [self._load("units", uid) for uid in self._load("batches", batch["id"])["company_unit_ids"]]
        with self._db() as db:
            for unit in units:
                row = by_company[unit["company"]["id"]]
                unit.update(preloaded=row.get("jobs", []), import_error=row.get("error_code"), captured_at=manifest["captured_at"],
                            source_manifest=str(source_manifest) if source_manifest else None)
                db.execute("UPDATE units SET data=? WHERE id=?", (json.dumps(unit), unit["id"]))
        return self.batch(batch["id"])

    def mark_scheduled(self, batch_id):
        batch = self._load("batches", batch_id)
        if batch["status"] == "CREATED":
            batch["status"] = "RUNNING"
            self._save_batch(batch)

    @staticmethod
    def _identity(job):
        url = job.get("canonical_url") or job.get("application_url") or job.get("url")
        return canonical_url(url) if url else _hash({k: job.get(k) for k in ("company_id", "requisition_id", "title")})

    def _is_verified(self, job):
        deadline = _date(job.get("deadline"))
        if not job.get("application_url") or job.get("active") is False or job.get("verification_status") == "CLOSED" or deadline and deadline <= self.clock():
            return False
        if hasattr(self.source, "trusted_employer_page") and self.source.trusted_employer_page(job, now=self.clock()):
            return True
        when = _date(job.get("retrieved_at") or job.get("last_seen_at"))
        source = job.get("source_url") or ""
        host = urlsplit(source).hostname or ""
        allowed = host in {"boards-api.greenhouse.io", "api.ashbyhq.com", "api.lever.co", "api.eu.lever.co"}
        return (job.get("mode") == "LIVE" and job.get("provider") in ATS_PROVIDERS and allowed
                and job.get("verification_status") == "OPEN_VERIFIED" and job.get("open_verified") is True
                and len(str(job.get("description", "")).strip()) >= 300
                and when is not None and self.clock() - timedelta(days=2) <= when <= self.clock() + timedelta(minutes=5)
                and ats_identity(job.get("application_url")) is not None)

    def _import_strongest(self, job):
        identity = self._identity(job)
        existing = next((old for old in self.v2.jobs() if self._identity(old) == identity), None)
        deadline = _date(job.get("deadline"))
        unavailable = job.get("verification_status") == "CLOSED" or job.get("active") is False or bool(deadline and deadline <= self.clock())
        when = _date(job.get("retrieved_at") or job.get("last_seen_at"))
        previous = _date((existing or {}).get("retrieved_at") or (existing or {}).get("last_seen_at"))
        source_host = urlsplit(job.get("source_url") or "").hostname
        official_source = job.get("provider") in ATS_PROVIDERS and source_host in {"boards-api.greenhouse.io", "api.ashbyhq.com", "api.lever.co", "api.eu.lever.co"}
        if job.get("provider") in {"employer_public", "public_jd"}:
            company = next((c for c in self.source.watchlist(True) if c["id"] == job.get("company_id")), None)
            official_source = bool(company and source_host == urlsplit(company.get("careers_url") or "").hostname)
        fresh_closure = (unavailable and official_source and job.get("mode") == "LIVE" and when is not None
                         and self.clock() - timedelta(days=2) <= when <= self.clock() + timedelta(minutes=5)
                         and (previous is None or when >= previous))
        if fresh_closure:
            # A source-confirmed closure outranks a previously open capture.
            # Keep the old full JD when a 404/closed notice has no description.
            merged = {**(existing or {}), **job, "active": False, "open_verified": False, "verification_status": "CLOSED"}
            if existing and not str(job.get("description") or "").strip():
                merged["description"] = existing.get("description", "")
            merged["provenance"] = list({_hash(p): p for p in (existing or {}).get("provenance", []) + job.get("provenance", [])}.values())
            return self.v2.import_job(merged)
        if existing and (existing.get("open_verified") or existing.get("verification_status") == "CLOSED") and not job.get("open_verified"):
            merged = dict(existing)
            merged["provenance"] = list({ _hash(p): p for p in existing.get("provenance", []) + job.get("provenance", [])}.values())
            return self.v2.import_job(merged)
        return self.v2.import_job(job)

    def _execute(self, batch, stage, unit):
        if stage == "plan":
            # Preserve public source measurements locally, including excluded
            # research outcomes. Only this artifact's reference enters Dapr.
            return {"unit_ids": batch["company_unit_ids"], "status": "PLANNED",
                    "source_manifest": batch.get("source_manifest", {}), "research": batch.get("research", {}),
                    "source_mode": batch["source_mode"]}
        if stage == "company":
            if unit.get("import_error"):
                raise ValueError("Imported company retrieval was unsuccessful")
            company = unit["company"]
            if "preloaded" in unit:
                raw = unit["preloaded"]
            elif company.get("ats"):
                # One public board snapshot, ranked locally before truncation.
                raw = self.source._ats_jobs(company, limit=100, preferences={"roles": ["software", "backend", "full stack", "machine learning", "applied AI", "platform", "data", "forward deployed"]})
            else:
                raw = asyncio.run(self.source.discover_company(company["id"], limit=min(batch["per_company_limit"], 10)))
            unique = deduplicate(raw)
            scored = [(deterministic_fit(job, batch["profile"], self.clock()), job) for job in unique]
            selected = sorted(scored, key=lambda pair: (bool(pair[0]["filter_reasons"]), -pair[0]["score"], pair[1].get("id", "")))[:batch["per_company_limit"]]
            ids = []
            with self._db() as db:
                for _, job in selected:
                    identity = self._identity(job)
                    # Shared IDs deduplicate the same posting across companies.
                    uid = hashlib.sha256((batch["id"] + identity).encode()).hexdigest()[:32]
                    value = {"id": uid, "batch_id": batch["id"], "kind": "job", "job": job,
                             "company": company, "preloaded": "preloaded" in unit}
                    db.execute("INSERT OR IGNORE INTO units VALUES(?,?,?,?)", (uid, batch["id"], "job", json.dumps(value)))
                    ids.append(uid)
            return {"status": "COMPANY_COMPLETE", "unit_ids": ids, "discovered_count": len(raw),
                    "duplicates_removed": len(raw) - len(unique), "candidate_count": len(ids), "not_selected_due_to_bound": len(unique)-len(ids),
                    "retrieval_mode": "IMPORTED_PUBLIC_CAPTURE" if "preloaded" in unit else "LIVE_FETCH",
                    "company_id": company["id"], "name": company["name"]}
        if stage == "job":
            job = dict(unit["job"])
            preliminary = deterministic_fit(job, batch["profile"], self.clock())
            if not preliminary["filter_reasons"] and not self._is_verified(job) and not unit.get("preloaded"):
                job = asyncio.run(self.source.retrieve_job(job))
            assessment = deterministic_fit(job, batch["profile"], self.clock())
            verified = self._is_verified(job)
            if assessment["closed"]:
                status = "CLOSED"
            elif assessment["filter_reasons"]:
                status = "FILTERED"
            elif not verified:
                status = "UNVERIFIED"
            else:
                status = "CANDIDATE" if assessment["shortlist_candidate"] else "REVIEW"
            # Raw search hits never overwrite a stronger existing employer JD.
            stored = self._import_strongest(job)
            identity = self._identity(job)
            with self._db() as db:
                previous = db.execute("SELECT first_batch_id FROM catalog WHERE identity=?", (identity,)).fetchone()
                db.execute("INSERT INTO catalog VALUES(?,?,?,?,?) ON CONFLICT(identity) DO UPDATE SET last_seen=excluded.last_seen,job_id=excluded.job_id",
                           (identity, stored["id"], _stamp(self.clock), _stamp(self.clock), batch["id"]))
            return {"status": status, "job_id": stored["id"], "job": stored, **assessment,
                    "verified_full_description": verified, "new_since_previous": previous is None or previous[0] == batch["id"]}
        if stage == "finalize":
            records = self._results(batch["id"])
            companies = records["companies"]
            jobs = sorted(records["jobs"], key=lambda row: (-row["score"], row["job_id"]))
            selected = [row for row in jobs if row["status"] == "CANDIDATE"][:batch["shortlist_limit"]]
            chosen = {row["job_id"] for row in selected}
            for job in jobs:
                if job["job_id"] in chosen:
                    job["status"] = "SHORTLISTED"
                elif job["status"] == "CANDIDATE":
                    job["status"] = "REVIEW"
            counts = {"companies_attempted": len(companies), "companies_succeeded": sum(c["status"] == "COMPANY_COMPLETE" for c in companies),
                      "companies_failed": sum(c["status"] != "COMPANY_COMPLETE" for c in companies),
                      "opportunities_discovered": sum(c.get("discovered_count", 0) for c in companies),
                      "duplicates_removed": sum(c.get("duplicates_removed", 0) for c in companies) + max(0, sum(c.get("candidate_count", 0) for c in companies) - records["job_unit_count"]),
                      "jobs_attempted": records["job_unit_count"], "jobs_failed": len(records["failed_jobs"]),
                      "not_selected_due_to_bound": sum(c.get("not_selected_due_to_bound", 0) for c in companies),
                      "closed_removed": sum(j["status"] == "CLOSED" for j in jobs),
                      "unsuitable_filtered": sum(j["status"] == "FILTERED" for j in jobs),
                      "full_descriptions_verified": sum(j["verified_full_description"] for j in jobs),
                      "strong_matches_shortlisted": len(selected), "new_opportunities": sum(j["new_since_previous"] for j in jobs), "model_calls": 0}
            batch.update(status="PARTIAL" if counts["companies_failed"] or counts["jobs_failed"] else "COMPLETE", counts=counts, jobs=jobs,
                         failed_jobs=records["failed_jobs"], completed_at=_stamp(self.clock))
            self._save_batch(batch)
            return {"status": batch["status"], "counts": counts}
        raise ValueError("Unknown V3 stage")

    def run_activity(self, batch_id, stage, unit_id=None):
        if stage not in STAGES:
            raise ValueError("Unknown V3 activity")
        unit_id = unit_id or ""
        start, stamp = time.perf_counter(), _stamp(self.clock)
        with self._lock:
            batch = self._load("batches", batch_id)
            unit = self._load("units", unit_id) if unit_id else None
            if unit and (unit["batch_id"] != batch_id or unit["kind"] != stage):
                raise ValueError("V3 unit does not belong to this activity")
            with self._db() as db:
                old = db.execute("SELECT * FROM stages WHERE batch_id=? AND stage=? AND unit_id=?", (batch_id, stage, unit_id)).fetchone()
                if old and old["result_ref"]:
                    data = json.loads(db.execute("SELECT data FROM artifacts WHERE ref=?", (old["result_ref"],)).fetchone()[0])
                    result = self._envelope(batch_id, unit_id, data, old["result_ref"], old["error_code"])
                    self._audit(db, batch_id, stage, unit_id, stamp, start, result, True)
                    return result
                external = stage == "company" and "preloaded" not in (unit or {}) or stage == "job" and not (unit or {}).get("preloaded") and not self._is_verified((unit or {}).get("job", {}))
                if old and old["state"] in {"IN_FLIGHT", "UNKNOWN"} and external:
                    db.execute("UPDATE stages SET state='UNKNOWN',error_code='RETRIEVAL_OUTCOME_UNRESOLVED' WHERE batch_id=? AND stage=? AND unit_id=?",
                               (batch_id, stage, unit_id))
                    result = self._envelope(batch_id, unit_id, {"status": "BLOCKED"}, None, "RETRIEVAL_OUTCOME_UNRESOLVED")
                    self._audit(db, batch_id, stage, unit_id, stamp, start, result, False)
                    return result
                db.execute("INSERT INTO stages VALUES(?,?,?,?,?,?) ON CONFLICT(batch_id,stage,unit_id) DO UPDATE SET state='IN_FLIGHT'",
                           (batch_id, stage, unit_id, "IN_FLIGHT", None, None))
            error = None
            try:
                data = self._execute(batch, stage, unit)
            except Exception as exc:
                code = str(getattr(exc, "code", "" )).upper()
                error = code if re.fullmatch(r"[A-Z][A-Z0-9_]{0,79}", code) else "DISCOVERY_UNIT_FAILED"
                data = {"status": "BLOCKED", "unit_ids": []}
            ref = "v3-" + uuid4().hex
            result = self._envelope(batch_id, unit_id, data, ref, error)
            with self._db() as db:
                db.execute("INSERT INTO artifacts VALUES(?,?)", (ref, json.dumps(data)))
                db.execute("UPDATE stages SET state=?,result_ref=?,error_code=? WHERE batch_id=? AND stage=? AND unit_id=?",
                           ("FAILED" if error else "COMPLETE", ref, error, batch_id, stage, unit_id))
                self._audit(db, batch_id, stage, unit_id, stamp, start, result, False)
            return result

    @staticmethod
    def _envelope(batch_id, unit_id, data, ref, error=None):
        return {"ok": error is None, "batch_id": batch_id, "unit_id": unit_id or None,
                "status": data["status"], "result_ref": ref, "error_code": error,
                "unit_ids": data.get("unit_ids", []), "counts": data.get("counts", {})}

    @staticmethod
    def _audit(db, batch_id, stage, unit_id, stamp, start, result, reused):
        db.execute("INSERT INTO attempts(batch_id,stage,unit_id,pid,started_at,duration_ms,status,error_code,result_ref,artifact_reused) VALUES(?,?,?,?,?,?,?,?,?,?)",
                   (batch_id, stage, unit_id, os.getpid(), stamp, round((time.perf_counter()-start)*1000, 2),
                    result["status"], result["error_code"], result["result_ref"], int(reused)))

    def _results(self, batch_id):
        output = {"companies": [], "jobs": [], "failed_jobs": [], "job_unit_count": 0}
        with self._db() as db:
            rows = db.execute("SELECT u.id,u.kind,u.data,s.result_ref,s.error_code,s.state,a.data AS result FROM units u LEFT JOIN stages s ON s.unit_id=u.id AND s.batch_id=u.batch_id LEFT JOIN artifacts a ON a.ref=s.result_ref WHERE u.batch_id=?", (batch_id,)).fetchall()
        for row in rows:
            if row["kind"] == "company":
                company = json.loads(row["data"])["company"]
                value = json.loads(row["result"]) if row["result"] else {"status": row["state"] or "PENDING"}
                output["companies"].append({**value, "unit_id": row["id"], "company_id": company["id"], "name": company["name"], "error_code": row["error_code"]})
            else:
                output["job_unit_count"] += 1
                value = json.loads(row["result"]) if row["result"] else {}
                if "job_id" in value:
                    output["jobs"].append(value)
                else:
                    output["failed_jobs"].append({"unit_id": row["id"], "status": value.get("status") or row["state"] or "PENDING",
                                                  "error_code": row["error_code"] or "RETRIEVAL_OUTCOME_UNRESOLVED"})
        return output

    def batch(self, batch_id):
        value = self._load("batches", batch_id)
        value.pop("profile", None)
        results = self._results(batch_id)
        value["companies"] = results["companies"]
        value.setdefault("jobs", results["jobs"])
        return value

    def batches(self):
        with self._db() as db:
            ids = [row[0] for row in db.execute("SELECT id FROM batches ORDER BY rowid DESC")]
        return [{key: value for key, value in self.batch(identity).items() if key not in {"jobs", "companies", "company_unit_ids"}} for identity in ids]

    def shortlist(self, batch_id):
        return [row for row in self.batch(batch_id)["jobs"] if row["status"] == "SHORTLISTED"]

    def attempts(self, batch_id):
        with self._db() as db:
            return [dict(row) for row in db.execute("SELECT stage,unit_id,pid,started_at,duration_ms,status,error_code,result_ref,artifact_reused FROM attempts WHERE batch_id=? ORDER BY seq", (batch_id,))]
