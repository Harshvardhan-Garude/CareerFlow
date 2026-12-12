"""V2 local application service with opaque durable-activity envelopes.

There is no ATS submission or outbound messaging here. A confirmed manual
application is a transaction in the local history. Private candidate evidence
can leave the process only through the guarded OpenAI provider after approval
of its exact minimized evidence packet and job version.
"""
from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor
import copy
from datetime import timedelta
import inspect
import json
from pathlib import Path
import re
import threading
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
import uuid
from typing import Literal

from pydantic import Field, create_model

from .core import canonical, evaluate_policy, match_candidate, parse_date, utcnow, validate_resume_claims
from .fixtures import build_fixtures
from .llm import LLMService, ModelUnavailable, ProviderOutcomeUnknown, StructuredOutputError, StrategyResult
from .llm_budget import BudgetError
from .memory import GraphMemory
from .evidence_selection import SELECTION_VERSION
from .gmail_readonly import OAuthSetupError
from .retrieval import RetrievalError
from .storage import digest, dumps
from .v2_discovery import DiscoveryError
from .v2_storage import V2Store


STAGES = ("retrieve_jd", "research_policy", "retrieve_evidence", "analyze_fit", "strategy", "tailor_resume", "outreach")
FINAL_STATES = {"APPLIED", "INTERVIEWING", "REJECTED", "OFFER", "CLOSED"}
_LOCKS = {}
_LOCKS_LOCK = threading.Lock()


class ActivityBlocked(RuntimeError):
    def __init__(self, code):
        self.code = code
        super().__init__(code)


def _call(value):
    if not inspect.isawaitable(value):
        return value
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(value)
    with ThreadPoolExecutor(max_workers=1) as worker:
        return worker.submit(asyncio.run, value).result()


def canonical_url(value):
    if not value:
        return None
    parsed = urlsplit(str(value).strip())
    if parsed.scheme not in {"https", "http"} or not parsed.hostname or parsed.username or parsed.password:
        raise ValueError("A public HTTP(S) application URL is required")
    query = [(k, v) for k, v in parse_qsl(parsed.query) if not k.lower().startswith("utm_") and k.lower() not in {"gh_src", "source", "ref", "refid", "trackingid"}]
    return urlunsplit((parsed.scheme.lower(), parsed.netloc.lower(), parsed.path.rstrip("/") or "/", urlencode(sorted(query)), ""))


def _redact(text, profile):
    text = str(text or "")
    for key in ("name", "email", "phone", "address", "linkedin", "website"):
        value = profile.get(key)
        if isinstance(value, str) and value:
            text = re.sub(re.escape(value), "[redacted]", text, flags=re.I)
    text = re.sub(r"[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}", "[redacted email]", text)
    text = re.sub(r"https?://\S+", "[redacted URL]", text)
    text = re.sub(r"(?<!\w)(?:\+?\d[ ()-]*){10,15}(?!\w)", "[redacted phone]", text)
    if re.search(r"\\(?:documentclass|begin|input|include|href|write|usepackage)\b", text):
        raise ActivityBlocked("PRIVATE_RAW_TEX_IN_EVIDENCE")
    return text


def minimized_candidate(profile):
    """Allowlist only; raw template, source spans, names and contacts stay local."""
    facts = []
    for item in profile.get("evidence", []):
        if item.get("verified"):
            facts.append({"id": item["id"], "claim": _redact(item.get("claim"), profile),
                          "kind": item.get("kind", "Experience"), "skills": [_redact(s, profile) for s in item.get("skills", [])],
                          "verified": True})
    return {"id": "candidate", "mode": profile.get("mode", "PRIVATE"), "seniority": profile.get("seniority", "mid"),
            "years_experience": profile.get("years_experience"),
            "skills": [_redact(s, profile) for s in profile.get("skills", [])], "evidence": facts}


class V2Service:
    def __init__(self, data_dir=None, *, llm=None, discovery=None, mail=None, memory_factory=None, resume_renderer=None, clock=None):
        self.store = V2Store(data_dir)
        self.data_dir = self.store.directory
        self.llm = llm or LLMService.from_env()
        self.discovery, self.mail = discovery, mail
        self.memory_factory = memory_factory or (lambda path: GraphMemory(path, mode="relate"))
        self.resume_renderer = resume_renderer
        self.clock = clock or utcnow
        self._memories = {}
        self._evidence_selections = {}
        with _LOCKS_LOCK:
            self._lock = _LOCKS.setdefault(str(self.store.path.resolve()), threading.RLock())
        with self.store.transaction() as db:
            if not self.store.get(db, "profile", "synthetic"):
                profile = build_fixtures(self.clock())["candidate"]
                profile.update(id="synthetic", kind="synthetic", version=1)
                profile["content_hash"] = digest(profile)
                self.store.put(db, "profile", "synthetic", profile)

    def now(self):
        return parse_date(self.clock()).isoformat()

    def close(self):
        for memory in self._memories.values():
            memory.close()
        self._memories.clear()
        self._evidence_selections.clear()

    def _audit(self, db, run_id, event, details=None):
        db.execute("INSERT INTO audit(run_id,at,event,data) VALUES(?,?,?,?)", (run_id, self.now(), event, dumps(details or {})))

    def audit(self, run_id, event, details=None):
        with self.store.transaction() as db:
            self._audit(db, run_id, event, details)

    def timeline(self, run_id):
        with self.store.connect() as db:
            return [{"seq": r[0], "at": r[1], "event": r[2], "details": json.loads(r[3])} for r in db.execute(
                "SELECT seq,at,event,data FROM audit WHERE run_id=? ORDER BY seq", (run_id,))]

    def profiles(self):
        with self.store.connect() as db:
            return self.store.all(db, "profile")

    def profile(self, profile_id="synthetic"):
        with self.store.connect() as db:
            profile = self.store.get(db, "profile", profile_id)
        if profile is None:
            raise ValueError("Unknown candidate profile")
        return profile

    def upsert_profile(self, profile, kind="private"):
        if kind not in {"synthetic", "private"}:
            raise ValueError("Profile kind must be synthetic or private")
        data = copy.deepcopy(profile)
        identity = data.get("id") or ("private" if kind == "private" else "synthetic")
        if kind == "synthetic" and data.get("mode") not in {"FIXTURE", "SYNTHETIC"}:
            raise ValueError("Synthetic profiles must be explicitly labeled fixture or synthetic")
        facts = data.get("evidence", [])
        if len({e.get("id") for e in facts}) != len(facts) or any(not e.get("id") or not isinstance(e.get("claim"), str) for e in facts):
            raise ValueError("Evidence needs unique stable IDs and claim text")
        data.update(id=identity, kind=kind, mode="PRIVATE" if kind == "private" else "FIXTURE")
        data.pop("content_hash", None)
        data.pop("version", None)
        content_hash = digest(data)
        with self._lock, self.store.transaction() as db:
            old = self.store.get(db, "profile", identity)
            if old and old["kind"] != kind:
                raise ValueError("A profile's privacy classification cannot be changed")
            if old and old.get("content_hash") == content_hash:
                return old
            if old:
                self.store.put(db, "profile_revision", f"{identity}:{old['version']}", old)
            data.update(version=(old or {}).get("version", 0)+1, content_hash=content_hash)
            self.store.put(db, "profile", identity, data)
            self.store.put(db, "profile_revision", f"{identity}:{data['version']}", data)
            for run in self.store.all(db, "run"):
                if run.get("profile_id") == identity and run["status"] not in FINAL_STATES:
                    run.update(approved_version=None, consent=None, version=run["version"]+1)
                    self.store.put(db, "run", run["id"], run)
                    self._audit(db, run["id"], "profile_changed", {"profile_version": data["version"]})
        return data

    def jobs(self):
        with self.store.connect() as db:
            return self.store.all(db, "job")

    def job(self, job_id):
        with self.store.connect() as db:
            job = self.store.get(db, "job", job_id)
        if job is None:
            raise ValueError("Unknown opportunity")
        return job

    def _equivalent_ats_source(self, old, new):
        """A configured board snapshot and its exact detail URL are provenance.

        This exception is deliberately narrower than excluding source_url from
        all job hashes: another host, board or post still changes the approval
        scope. All other material job fields must also remain identical.
        """
        if not self.discovery or not hasattr(self.discovery, "watchlist"):
            return False
        try:
            company = next((c for c in self.discovery.watchlist(True)
                            if canonical(c.get("id")) == new["company_id"]), None)
            if not company or company.get("ats") not in {"greenhouse", "lever", "lever-eu"}:
                return False
            ats, board = company["ats"], str(company.get("board_id") or "")
            post = str(new.get("source_post_id") or "")
            if not board or not post or old.get("source_post_id") != new.get("source_post_id"):
                return False
            expected_host = {"greenhouse": "boards-api.greenhouse.io", "lever": "api.lever.co", "lever-eu": "api.eu.lever.co"}[ats]
            base = f"/v1/boards/{board}/jobs" if ats == "greenhouse" else f"/v0/postings/{board}"
            if not re.fullmatch(r"[A-Za-z0-9_-]+", board) or not re.fullmatch(r"[A-Za-z0-9_-]+", post):
                return False
            for item in (old, new):
                parsed = urlsplit(item.get("source_url") or "")
                if (parsed.scheme != "https" or parsed.hostname != expected_host or parsed.username or parsed.password
                        or parsed.fragment or parsed.port not in {None, 443} or item.get("provider") != ats
                        or parsed.path.rstrip("/") not in {base, base + "/" + post}):
                    return False
                allowed = {("content", "true")} if ats == "greenhouse" else {("mode", "json")}
                if any(pair not in allowed for pair in parse_qsl(parsed.query, keep_blank_values=True)):
                    return False
            return True
        except (ValueError, TypeError, KeyError, OSError):
            return False

    def import_job(self, job):
        data = copy.deepcopy(job)
        company = canonical(data.get("company_id") or data.get("company", ""))
        if not company or not data.get("title"):
            raise ValueError("Company and title are required")
        url = canonical_url(data.get("canonical_url") or data.get("application_url") or data.get("url"))
        req = canonical(data.get("requisition_id") or "")
        keys = (["req:"+company+":"+req] if req else []) + (["url:"+url] if url else [])
        if not keys:
            # Full pasted JD has a stable content identity, never a guessed requisition.
            keys = ["text:"+company+":"+digest({"title": data["title"], "description": data.get("description", "")})]
        data.update(company_id=company, canonical_url=url, application_url=url,
                    requisition_id=data.get("requisition_id") or "unverified-"+digest(keys)[:16])
        data.setdefault("verification_status", "UNVERIFIED")
        data["open_verified"] = data.get("verification_status") == "OPEN_VERIFIED" and data.get("open_verified") is True
        data.setdefault("mode", "LOCAL")
        data.setdefault("requirements", [])
        data.setdefault("preferred", [])
        data.setdefault("requirements_classified", False)
        data.setdefault("active", data.get("verification_status") != "CLOSED")
        data.setdefault("provenance", [])
        if not isinstance(data["provenance"], list):
            data["provenance"] = [data["provenance"]]
        with self._lock, self.store.transaction() as db:
            existing = [r[0] for key in keys if (r := db.execute("SELECT job_id FROM job_keys WHERE key=?", (key,)).fetchone())]
            if len(set(existing)) > 1:
                raise ValueError("Conflicting job identities require manual merge review")
            identity = existing[0] if existing else "job-"+uuid.uuid4().hex
            old = self.store.get(db, "job", identity, {})
            provenance = {digest(x): x for x in old.get("provenance", [])+data["provenance"]}
            data = {**old, **data, "id": identity, "provenance": list(provenance.values()), "last_seen_at": self.now()}
            hash_fields = {k: v for k, v in data.items() if k not in {"id", "content_hash", "version", "last_seen_at", "retrieved_at", "provenance"}}
            data["content_hash"] = digest(hash_fields)
            if old.get("content_hash"):
                prior_fields = {k: v for k, v in old.items() if k not in {"id", "content_hash", "version", "last_seen_at", "retrieved_at", "provenance"}}
                same_material = hash_fields == prior_fields
                if not same_material and self._equivalent_ats_source(old, data):
                    same_material = {k: v for k, v in hash_fields.items() if k != "source_url"} == {k: v for k, v in prior_fields.items() if k != "source_url"}
                if same_material:
                    # Preserve the already-authorized legacy hash. Rehashing
                    # after the next identical detail refresh must not invalidate
                    # a hash preserved by the board/detail equivalence above.
                    data["content_hash"] = old["content_hash"]
            changed = data["content_hash"] != old.get("content_hash")
            data["version"] = old.get("version", 0)+int(changed)
            self.store.put(db, "job", identity, data)
            for key in keys:
                db.execute("INSERT OR IGNORE INTO job_keys VALUES(?,?)", (key, identity))
            if changed:
                for run in self.store.all(db, "run"):
                    if run.get("job_id") == identity and run["status"] not in FINAL_STATES:
                        run.update(approved_version=None, consent=None, version=run["version"]+1)
                        self.store.put(db, "run", run["id"], run)
        return data

    def import_jobs(self, jobs):
        return [self.import_job(job) for job in jobs]

    def create_run(self, job_id, profile_id="synthetic"):
        self.job(job_id)
        profile = self.profile(profile_id)
        with self.store.transaction() as db:
            key = profile_id+":"+job_id
            row = db.execute("SELECT run_id FROM run_keys WHERE key=?", (key,)).fetchone()
            if row:
                return self.store.get(db, "run", row[0])
            identity = uuid.uuid4().hex
            run = {"id": identity, "workflow_id": "cf-v2-"+identity, "protocol_version": 2, "kind": "opportunity",
                   "job_id": job_id, "profile_id": profile_id, "status": "DISCOVERED", "version": 1, "approved_version": None,
                   "consent": None, "consent_history": [], "evidence_selection_version": SELECTION_VERSION,
                   "stages": {}, "created_at": self.now(), "strategy": None,
                   "referral_status": "NOT_SENT", "followup_status": "NOT_SCHEDULED", "response_received": False}
            if profile["kind"] == "private":
                run["wait_seconds"] = {"referral": 172800, "followup": 604800}
            self.store.put(db, "run", identity, run)
            db.execute("INSERT INTO run_keys VALUES(?,?)", (key, identity))
            self._audit(db, identity, "created", {"protocol_version": 2})
            return run

    def create_batch_run(self, kind, payload=None):
        if kind not in {"discovery", "mailbox"}:
            raise ValueError("Unknown V2 batch kind")
        identity = uuid.uuid4().hex
        run = {"id": identity, "workflow_id": "cf-v2-"+identity, "protocol_version": 2, "kind": kind,
               "status": "DISCOVERED", "version": 1, "stages": {}, "created_at": self.now(), "payload": payload or {}}
        with self.store.transaction() as db:
            self.store.put(db, "run", identity, run)
        return run

    def run(self, run_id):
        with self.store.connect() as db:
            run = self.store.get(db, "run", run_id)
        if run is None:
            raise ValueError("Unknown V2 run")
        if run["status"] == "MATERIALS_READY" and run.get("strategy") in {"NEEDS_REVIEW", "HOLD"}:
            run["status"] = run["strategy"]
        return run

    def runs(self):
        with self.store.connect() as db:
            runs = self.store.all(db, "run")
        for run in runs:
            if run["status"] == "MATERIALS_READY" and run.get("strategy") in {"NEEDS_REVIEW", "HOLD"}:
                run["status"] = run["strategy"]
        return runs

    def artifact(self, ref):
        with self.store.connect() as db:
            return self.store.read_artifact(db, ref)

    def run_detail(self, run_id):
        run = self.run(run_id)
        result = {"run": run, "artifacts": {stage: self.artifact(record["result_ref"]) for stage, record in run["stages"].items() if record.get("result_ref")},
                  "timeline": self.timeline(run_id)}
        if run["kind"] == "opportunity":
            result.update(job=self.job(run["job_id"]), profile=self.profile(run["profile_id"]))
        return result

    def _packet(self, run):
        profile, job = self.profile(run["profile_id"]), self.job(run["job_id"])
        return self._packet_for(profile, job, run=run)

    @staticmethod
    def _selected_candidate(profile, facts):
        # Skills without selected supporting evidence are not transmitted.
        skills = sorted({s for e in facts for s in e.get("skills", [])}, key=lambda s: (s.casefold(), s))
        candidate = minimized_candidate({**profile, "skills": skills, "evidence": facts})
        if type(profile.get("years_experience_is_lower_bound")) is bool:
            candidate["years_experience_is_lower_bound"] = profile["years_experience_is_lower_bound"]
        if profile.get("experience_source") in {"USER_STATED", "USER_STATED_V3_BRIEF", "USER_CONFIRMED", "VERIFIED_EMPLOYMENT_DATES"}:
            candidate["experience_source"] = profile["experience_source"]
        return candidate

    def _packet_for(self, profile, job, *, run=None, selected=None):
        version = (run or {}).get("evidence_selection_version")
        if version:
            if version != SELECTION_VERSION:
                raise ActivityBlocked("EVIDENCE_SELECTION_VERSION_UNSUPPORTED")
            selected = selected or self._select_evidence(profile, job)
            candidate = self._selected_candidate(profile, selected["evidence"])
        else:
            candidate = minimized_candidate(profile)
        packet = {"destination": "https://api.openai.com/v1", "profile_version": profile["version"], "job_hash": job["content_hash"],
                  "candidate": candidate, "job": self._model_job(job),
                  "operations": ["fit_v2", "strategy", "materials", "outreach"]}
        if version:
            packet["evidence_selection_version"] = version
        return packet

    def _graph_context(self, profile):
        memory = self._memories.get(profile["id"])
        if memory is None:
            memory = self.memory_factory(self.data_dir / ("memory-"+digest(profile["id"])[:16]+".rl"))
            self._memories[profile["id"]] = memory
        with self.store.connect() as db:
            history = self._history(db, profile)
            interactions = [{**json.loads(row[1]), "id": row[0], "application_id": row[2]} for row in db.execute(
                "SELECT event_id,data,run_id FROM mail_events WHERE run_id IS NOT NULL")]
        applications = [r for r in self.runs() if r.get("profile_id") == profile["id"]]
        application_ids = {r["id"] for r in applications}
        for application in applications:
            prepared = application["stages"].get("tailor_resume")
            if prepared:
                claims = self.artifact(prepared["result_ref"])["data"]["data"]["resume_claims"]
                application.update(resume_markdown="\n\n".join(c["text"] for c in claims), evidence_ids=[c["evidence_id"] for c in claims])
        jobs = self.jobs()
        snapshot = {"candidate": profile, "jobs": jobs, "policies": [self.policy(j["company_id"]) for j in jobs],
                    "contacts": profile.get("contacts", []), "applications": applications+[h for h in history if h["id"] not in application_ids],
                    "interactions": [i for i in interactions if i["application_id"] in application_ids]}
        memory.sync_snapshot(snapshot)
        return memory, history

    @staticmethod
    def _validate_selected(profile, facts):
        expected = {e["id"]: e for e in profile.get("evidence", []) if e.get("verified") is True}
        identities = [e.get("id") for e in facts]
        if len(set(identities)) != len(identities) or any(expected.get(e.get("id")) != e for e in facts):
            raise ActivityBlocked("GRAPH_EVIDENCE_MISMATCH")

    def _select_evidence(self, profile, job, *, memory=None):
        key = digest({"algorithm": SELECTION_VERSION, "profile": profile["content_hash"], "job": job["content_hash"]})
        if memory is None and key in self._evidence_selections:
            return copy.deepcopy(self._evidence_selections[key])
        if memory is None:
            memory, _ = self._graph_context(profile)
        selected = memory.evidence_for_job(profile["id"], job["id"])
        self._validate_selected(profile, selected["evidence"])
        if selected["selection"].get("selected_ids") != [e["id"] for e in selected["evidence"]]:
            raise ActivityBlocked("GRAPH_EVIDENCE_MISMATCH")
        self._evidence_selections[key] = copy.deepcopy(selected)
        return selected

    @staticmethod
    def _model_job(job):
        return {key: job.get(key) for key in ("company_id", "company", "title", "requisition_id", "description", "location", "seniority", "requirements", "preferred")}

    def consent_preview(self, run_id):
        with self._lock:
            run = self.run(run_id)
            profile, job = self.profile(run["profile_id"]), self.job(run["job_id"])
            selected = self._select_evidence(profile, job) if run.get("evidence_selection_version") else None
            packet = self._packet_for(profile, job, run=run, selected=selected)
            return {"run_id": run_id, "profile_version": packet["profile_version"], "payload_hash": digest(packet), "preview": packet,
                    "selection": selected["selection"] if selected else {"algorithm": "legacy-all-verified", "selected_count": len(packet["candidate"]["evidence"])},
                    "requires_consent": profile["kind"] == "private",
                    "scope": "Exact minimized candidate evidence and full public job; local policy and prior model suggestions may be added as context. Selection reasons are local preview metadata. No contacts, mail, raw TeX or source spans."}

    def grant_consent(self, run_id, payload_hash, profile_version):
        with self._lock, self.store.transaction() as db:
            run = self.store.get(db, "run", run_id)
            if run is None:
                raise ValueError("Unknown V2 run")
            # The write transaction excludes a concurrent profile/job update
            # between checking the preview and committing its authorization.
            profile = self.store.get(db, "profile", run["profile_id"])
            job = self.store.get(db, "job", run["job_id"])
            selected = self._select_evidence(profile, job) if run.get("evidence_selection_version") else None
            packet = self._packet_for(profile, job, run=run, selected=selected)
            if digest(packet) != payload_hash or profile["version"] != profile_version:
                raise ValueError("Consent preview is stale; review the current evidence packet")
            if (run.get("consent") or {}).get("payload_hash") == payload_hash:
                return run
            ref = self.store.artifact(db, run_id, "consent_packet", payload_hash,
                                      {"packet": packet, "selection": selected["selection"] if selected else None,
                                       "profile_hash": profile["content_hash"], "authorized_at": self.now()})
            run["consent"] = {"payload_hash": payload_hash, "profile_version": profile_version, "at": self.now(), "destination": "openai", "packet_ref": ref}
            history = run.setdefault("consent_history", [])
            if ref not in [item.get("packet_ref") for item in history]:
                history.append(copy.deepcopy(run["consent"]))
            self.store.put(db, "run", run_id, run)
            self._audit(db, run_id, "private_evidence_authorized", {"payload_hash": payload_hash, "profile_version": profile_version, "packet_ref": ref})
            return run

    def _authorize(self, run, *, profile=None, packet=None):
        profile = profile or self.profile(run["profile_id"])
        if profile["kind"] != "private" or self.llm.provider == "offline":
            return
        if self.llm.provider != "openai":
            raise ActivityBlocked("PRIVATE_PROVIDER_NOT_ALLOWED")
        consent = run.get("consent") or {}
        if consent.get("payload_hash") != digest(packet or self._packet(run)) or consent.get("profile_version") != profile["version"]:
            raise ActivityBlocked("PRIVATE_CONSENT_REQUIRED")

    def save_policy(self, company_id, policy):
        data = copy.deepcopy(policy)
        data["company_id"] = canonical(company_id)
        if data.get("status") == "VERIFIED":
            if not all(data.get(k) for k in ("source_url", "excerpt", "verified_at")):
                raise ValueError("Verified policy requires dated source evidence")
            if data.get("mode") != "FIXTURE":
                host = urlsplit(data["source_url"]).hostname
                google = data["company_id"] == "google" and host == "support.google.com" and data.get("application_limit") == 3 and data.get("window_days") == 30 and data.get("reapply_days") == 90
                if not google and not data.get("human_verified"):
                    raise ValueError("Model policy suggestions require explicit source review before enforcement")
            for key in ("application_limit", "window_days", "reapply_days"):
                if data.get(key) is not None and (type(data[key]) is not int or not 1 <= data[key] <= 3650):
                    raise ValueError("Invalid policy numeric bound")
        with self.store.transaction() as db:
            self.store.put(db, "policy", data["company_id"], data)
        return data

    def policy(self, company_id):
        with self.store.connect() as db:
            return self.store.get(db, "policy", canonical(company_id), {"company_id": canonical(company_id), "status": "UNKNOWN", "mode": "LOCAL", "application_limit": None, "window_days": None, "reapply_days": None})

    def _history(self, db, profile):
        return [{**h, "company_id": canonical(h["company_id"]), "requisition_id": canonical(h["requisition_id"])} for h in profile.get("existing_applications", [])] + [h for h in self.store.all(db, "history") if h["candidate_id"] == profile["id"]]

    def _uncertainty_context(self, run, db):
        profile, job = self.profile(run["profile_id"]), self.job(run["job_id"])
        policy = self.store.get(db, "policy", job["company_id"], {"status": "UNKNOWN"})
        history = self._history(db, profile)
        issues = []
        if policy.get("status") != "VERIFIED" or (policy.get("mode") == "FIXTURE" and job.get("mode") != "FIXTURE"):
            issues.append("UNKNOWN_POLICY")
        if not profile.get("history_complete"):
            issues.append("INCOMPLETE_HISTORY")
        # This is a separate known-facts check, not a policy promotion. Its
        # temporary flags isolate hard restrictions from the two uncertainty
        # reasons the user may acknowledge. The persisted records stay intact.
        known = evaluate_policy({**profile, "history_complete": True}, job, {**policy, "status": "VERIFIED"}, history, [], self.clock(), run["id"])
        if job.get("mode") != "FIXTURE" and (not job.get("open_verified") or not job.get("application_url")):
            known.update(status="INELIGIBLE", reasons=known["reasons"]+["The live employer application opening is not verified."])
        scope = {"profile_hash": profile["content_hash"], "job_hash": job["content_hash"], "policy": policy, "history": history,
                 "version": run["version"], "materials_hash": self._approval_hash(run), "issues": issues}
        materials_current = run.get("material_profile_hash") == profile["content_hash"] and run.get("material_job_hash") == job["content_hash"]
        return {"version": run["version"], "review_hash": digest(scope), "issues": issues, "known_constraints": known, "materials_current": materials_current,
                "can_acknowledge": bool(issues and run.get("materials_hash") and materials_current and known["status"] == "ELIGIBLE"),
                "warning": "Unknown policy and incomplete history remain unknown. This permits a reviewed manual decision only; all known limits and duplicate checks still apply."}

    def uncertainty_preview(self, run_id):
        with self.store.connect() as db:
            run = self.store.get(db, "run", run_id)
            if not run or run["kind"] != "opportunity":
                raise ValueError("Select an opportunity run")
            return self._uncertainty_context(run, db)

    def review_uncertainty(self, run_id, version, review_hash, accepted=True):
        if accepted is not True:
            raise ValueError("Explicit acknowledgment of the displayed uncertainty is required")
        with self._lock, self.store.transaction() as db:
            run = self.store.get(db, "run", run_id)
            if not run or run["status"] in FINAL_STATES:
                raise ValueError("A pending opportunity is required")
            preview = self._uncertainty_context(run, db)
            if type(version) is not int or version != preview["version"] or review_hash != preview["review_hash"]:
                raise ValueError("Uncertainty review is stale; inspect the current facts")
            if not preview["can_acknowledge"]:
                raise ValueError("Known restrictions or invalid history cannot be overridden")
            run["uncertainty_review"] = {"review_hash": review_hash, "version": version, "issues": preview["issues"], "at": self.now()}
            self.store.put(db, "run", run_id, run)
            self._audit(db, run_id, "uncertainty_acknowledged", {"review_hash": review_hash, "version": version, "issues": preview["issues"], "manual_only": True})
            return run

    def _assessment(self, run, db=None):
        if db is None:
            with self.store.connect() as conn:
                return self._assessment(run, conn)
        profile, job = self.profile(run["profile_id"]), self.job(run["job_id"])
        policy = self.store.get(db, "policy", job["company_id"], {"status": "UNKNOWN"})
        if policy.get("mode") == "FIXTURE" and job.get("mode") != "FIXTURE":
            policy = {**policy, "status": "UNKNOWN"}
        eligibility = evaluate_policy(profile, job, policy, self._history(db, profile), [], self.clock(), run["id"])
        uncertainty = self._uncertainty_context(run, db)
        acknowledgment = run.get("uncertainty_review") or {}
        acknowledged = uncertainty["can_acknowledge"] and acknowledgment.get("review_hash") == uncertainty["review_hash"]
        if acknowledged:
            eligibility = {**uncertainty["known_constraints"], "status": "ACKNOWLEDGED_UNCERTAINTY", "policy_status": policy.get("status", "UNKNOWN"),
                           "uncertainty": uncertainty["issues"], "reasons": uncertainty["known_constraints"]["reasons"]+[uncertainty["warning"]]}
        matching = match_candidate(profile, job)
        fit_record = run["stages"].get("analyze_fit")
        fit = self.artifact(fit_record["result_ref"])["data"] if fit_record else {}
        prefilter = self._prefilter(profile, job)
        strategy = "APPLY_FIRST"
        if prefilter:
            strategy = "SKIP"
            matching["reasons"].append(prefilter)
        elif eligibility["status"] == "INELIGIBLE":
            strategy = "HOLD"
        elif eligibility["status"] not in {"ELIGIBLE", "ACKNOWLEDGED_UNCERTAINTY"}:
            strategy = "NEEDS_REVIEW"
        elif not job.get("open_verified") and job.get("mode") != "FIXTURE":
            strategy = "NEEDS_REVIEW"
        elif not job.get("requirements_classified") and not run["stages"].get("analyze_fit"):
            strategy = "NEEDS_REVIEW"
        elif matching["score"] < 45 and job.get("requirements_classified"):
            strategy = "SKIP"
        elif fit.get("data", {}).get("score", 100) < 45 and fit.get("data", {}).get("required_qualifications"):
            strategy = "SKIP"
        contacts = [c for c in profile.get("contacts", []) if c.get("verified") and canonical(c.get("company_id")) == job["company_id"]]
        if strategy == "APPLY_FIRST" and contacts:
            strategy = "REFERRAL_FIRST"
        remaining = eligibility.get("remaining_slots")
        if strategy in {"APPLY_FIRST", "REFERRAL_FIRST"} and remaining is not None:
            competitors = [j for j in self.store.all(db, "job") if j["company_id"] == job["company_id"] and j.get("active", True)]
            ranking_profile = {**profile, "history_complete": True} if acknowledged else profile
            ranking_policy = {**policy, "status": "VERIFIED"} if acknowledged else policy
            eligible = [j for j in competitors if evaluate_policy(ranking_profile, j, ranking_policy, self._history(db, profile), [], self.clock())["status"] == "ELIGIBLE"]
            eligible.sort(key=lambda j: (-match_candidate(profile, j)["score"], j["id"]))
            if job["id"] not in [j["id"] for j in eligible[:remaining]]:
                strategy = "HOLD"
                eligibility["reasons"].append("A higher ranked opportunity uses the scarce company slot.")
        if policy.get("referral_before_apply") is True and run.get("referral_status") != "RECEIVED" and strategy == "APPLY_FIRST":
            strategy = "REFERRAL_FIRST" if contacts else "NEEDS_REVIEW"
        return {"strategy": strategy, "eligibility": eligibility, "matching": matching, "reasons": eligibility["reasons"]+matching["reasons"]}

    @staticmethod
    def _envelope(run_id, status, ref=None, error=None):
        return {"ok": error is None, "run_id": run_id, "status": status, "result_ref": ref, "error_code": error}

    @staticmethod
    def _prefilter(profile, job):
        if not job.get("active", True) or job.get("verification_status") == "CLOSED":
            return "The source says this opening is closed."
        years = profile.get("years_experience")
        exact_early_career = type(years) in {int, float} and 0 <= years <= 4 and profile.get("years_experience_is_lower_bound") is not True
        if exact_early_career and re.search(r"\b(?:staff|principal|director|vice president|chief)\b", job.get("title", ""), re.I):
            return "The title explicitly targets a senior leadership level beyond this early-career profile."
        return None

    def _stage_hash(self, run, stage):
        if run["kind"] != "opportunity":
            return digest({"stage": stage, "payload": run.get("payload", {})})
        job, profile = self.job(run["job_id"]), self.profile(run["profile_id"])
        if stage == "retrieve_jd":
            values = {"stage": stage, "job_id": job["id"]}
            if run.get("retrieval_revision") is not None:
                values["retrieval_revision"] = run["retrieval_revision"]
            return digest(values)
        values = {"stage": stage, "job": job["content_hash"]}
        if stage not in {"research_policy"}:
            values["profile"] = profile["content_hash"]
            if run.get("evidence_selection_version"):
                values["evidence_selection_version"] = run["evidence_selection_version"]
        if stage in {"strategy", "tailor_resume", "outreach"}:
            with self.store.connect() as db:
                values.update(policy=self.policy(job["company_id"]), history=self._history(db, profile))
        if stage == "strategy":
            values["uncertainty_review"] = run.get("uncertainty_review")
            if run.get("uncertainty_review"):
                with self.store.connect() as db:
                    values["uncertainty_scope"] = self._uncertainty_context(run, db)["review_hash"]
        if stage in {"analyze_fit", "strategy", "tailor_resume", "outreach"}:
            values["provider"] = {"provider": self.llm.provider, "model": getattr(self.llm, "model", None)}
        return digest(values)

    def refresh_retrieval(self, run_id):
        """Request a new retrieval for a blocked, not-yet-assessed opportunity.

        Historical artifacts and attached results remain intact until a new
        retrieval succeeds. This grants no consent and resumes no workflow.
        Legacy runs without a revision retain their byte-identical cache keys.
        """
        safe_failures = {"INPUT_TOO_LARGE", "PRIVATE_CONSENT_REQUIRED", "FULL_JD_REQUIRED", "FULL_JD_TOO_LARGE"}
        assessed = ("analyze_fit", "strategy", "tailor_resume", "outreach")
        with self._lock, self.store.transaction() as db:
            run = self.store.get(db, "run", run_id)
            if (not run or run.get("kind") != "opportunity" or run.get("status") != "BLOCKED"
                    or run.get("blocked_stage") not in {"retrieve_jd", "retrieve_evidence", "analyze_fit"}
                    or run.get("error_code") not in safe_failures):
                raise ValueError("Retrieval refresh requires a blocked pre-assessment input or consent check")
            if any(stage in run.get("stages", {}) for stage in assessed) or db.execute(
                    "SELECT 1 FROM artifacts WHERE run_id=? AND stage IN ('analyze_fit','strategy','tailor_resume','outreach') LIMIT 1", (run_id,)).fetchone():
                raise ValueError("A completed assessment must be preserved; this refresh is only for pre-assessment recovery")
            outstanding_fit = False
            for row in db.execute("SELECT event,data FROM audit WHERE run_id=? ORDER BY seq", (run_id,)):
                details = json.loads(row[1])
                if details.get("stage") != "analyze_fit": continue
                if row[0] == "activity_started": outstanding_fit = True
                elif row[0] == "activity_blocked":
                    if details.get("error_code") not in safe_failures:
                        raise ValueError("A prior fit attempt requires review before retrieval can change")
                    outstanding_fit = False
                elif row[0] == "activity_completed":
                    raise ValueError("A completed assessment must be preserved")
            if outstanding_fit:
                raise ValueError("An unfinished fit attempt requires reconciliation before retrieval can change")
            run["retrieval_revision"] = int(run.get("retrieval_revision", 0)) + 1
            run.update(consent=None, approved_version=None)
            self.store.put(db, "run", run_id, run)
            self._audit(db, run_id, "retrieval_refresh_requested", {"retrieval_revision":run["retrieval_revision"],
                "previous_result_ref":run.get("stages", {}).get("retrieve_jd", {}).get("result_ref"),
                "previous_artifacts_retained":True, "consent_granted":False})
            return run

    def run_activity(self, run_id, stage):
        """Only this safe envelope is suitable as a Dapr activity result."""
        if stage not in STAGES + ("discovery_search", "process_mail"):
            return self._envelope(run_id, "BLOCKED", error="UNKNOWN_STAGE")
        with self._lock:
            run = self.run(run_id)
            input_hash = self._stage_hash(run, stage)
            with self.store.connect() as db:
                cached = self.store.cached(db, run_id, stage, input_hash)
                attached = run["stages"].get(stage)
                if attached and attached.get("input_hash") == input_hash:
                    # A reviewed edit supersedes the generated artifact for
                    # these same inputs; a workflow resume must preserve it.
                    cached = {"ref": attached["result_ref"], "data": self.store.read_artifact(db, attached["result_ref"])}
            if cached:
                try:
                    if stage in {"retrieve_evidence", "analyze_fit", "strategy", "tailor_resume", "outreach"}:
                        self._authorize(run)
                except ActivityBlocked as exc:
                    return self._blocked(run_id, stage, exc.code)
                with self.store.transaction() as db:
                    latest = self.store.get(db, "run", run_id)
                    latest["stages"][stage] = {"result_ref": cached["ref"], "input_hash": input_hash, "status": cached["data"]["status"]}
                    if latest["status"] not in FINAL_STATES:
                        latest.update(status=cached["data"]["status"], error_code=None)
                    if stage == "strategy":
                        latest["strategy"] = cached["data"]["data"]["data"]["strategy"]
                    if stage == "tailor_resume" and latest.get("materials_hash") != digest(cached["data"]["data"]):
                        latest.update(materials_hash=digest(cached["data"]["data"]), version=latest["version"]+1, approved_version=None,
                                      material_profile_hash=self.profile(latest["profile_id"])["content_hash"], material_job_hash=self.job(latest["job_id"])["content_hash"])
                    self.store.put(db, "run", run_id, latest)
                    self._audit(db, run_id, "activity_reused", {"stage": stage, "result_ref": cached["ref"]})
                return self._envelope(run_id, cached["data"]["status"], cached["ref"])
            self.audit(run_id, "activity_started", {"stage": stage})
            try:
                if stage in {"analyze_fit", "strategy", "tailor_resume", "outreach"}:
                    self._authorize(run)
                data, status = self._execute(run, stage)
                result = {"stage": stage, "status": status, "data": data, "completed_at": self.now()}
                with self.store.transaction() as db:
                    ref = self.store.artifact(db, run_id, stage, input_hash, result)
                    latest = self.store.get(db, "run", run_id)
                    latest["stages"][stage] = {"result_ref": ref, "input_hash": input_hash, "status": status}
                    latest.update(status=status, error_code=None)
                    if stage == "strategy":
                        latest["strategy"] = data["data"]["strategy"]
                    if stage == "tailor_resume":
                        material_hash = digest(data)
                        if latest.get("materials_hash") != material_hash:
                            latest.update(materials_hash=material_hash, version=latest["version"]+1, approved_version=None,
                                          material_profile_hash=self.profile(latest["profile_id"])["content_hash"],
                                          material_job_hash=self.job(latest["job_id"])["content_hash"])
                    if stage == "outreach":
                        outreach_hash = digest(data)
                        if latest.get("outreach_hash") != outreach_hash:
                            latest.update(outreach_hash=outreach_hash, version=latest["version"]+1, approved_version=None)
                    self.store.put(db, "run", run_id, latest)
                    self._audit(db, run_id, "activity_completed", {"stage": stage, "result_ref": ref, "cache_hit": bool(data.get("cache_hit")) if isinstance(data, dict) else False})
                if stage == "retrieve_evidence":
                    self._authorize(self.run(run_id))
                return self._envelope(run_id, status, ref)
            except ActivityBlocked as exc:
                return self._blocked(run_id, stage, exc.code)
            except BudgetError:
                return self._blocked(run_id, stage, "MODEL_BUDGET_BLOCKED")
            except ProviderOutcomeUnknown:
                return self._blocked(run_id, stage, "MODEL_OUTCOME_UNKNOWN")
            except ModelUnavailable:
                return self._blocked(run_id, stage, "MODEL_NOT_CONFIGURED")
            except StructuredOutputError:
                return self._blocked(run_id, stage, "MODEL_VALIDATION_FAILED")
            except (RetrievalError, DiscoveryError, OAuthSetupError) as exc:
                provider_code = getattr(exc, "code", None)
                if isinstance(exc, OAuthSetupError) and provider_code is None and len(exc.args) == 1:
                    # This module's exception contract uses a fixed code as
                    # its sole argument rather than a .code attribute.
                    provider_code = exc.args[0]
                code = provider_code.upper() if isinstance(provider_code, str) else ""
                if not re.fullmatch(r"[A-Z][A-Z0-9_]{0,79}", code):
                    code = "PROVIDER_FAILED"
                return self._blocked(run_id, stage, code)
            except Exception as exc:
                # Provider exceptions may contain private request bodies/URLs.
                # Cloud history receives a fixed class-derived code only.
                code = "INPUT_TOO_LARGE" if isinstance(exc, ValueError) and "16000-token" in str(exc) else "ACTIVITY_FAILED"
                return self._blocked(run_id, stage, code)

    def _blocked(self, run_id, stage, code):
        with self.store.transaction() as db:
            run = self.store.get(db, "run", run_id)
            run.update(status="BLOCKED", error_code=code, blocked_stage=stage)
            self.store.put(db, "run", run_id, run)
            self._audit(db, run_id, "activity_blocked", {"stage": stage, "error_code": code})
        return self._envelope(run_id, "BLOCKED_PRIVATE_CONSENT" if code == "PRIVATE_CONSENT_REQUIRED" else "BLOCKED", error=code)

    def _stage_data(self, run, stage):
        record = run["stages"].get(stage)
        if not record:
            raise ActivityBlocked("PREREQUISITE_MISSING")
        if record["input_hash"] != self._stage_hash(run, stage):
            raise ActivityBlocked("PREREQUISITE_STALE")
        return self.artifact(record["result_ref"])["data"]

    def _model(self, run, operation, extra=None, schema=None):
        evidence = self._stage_data(run, "retrieve_evidence")
        profile = self.profile(run["profile_id"])
        job = self.job(run["job_id"])
        if run.get("evidence_selection_version"):
            self._validate_selected(profile, evidence["evidence"])
            selected = {"evidence": evidence["evidence"], "selection": evidence["selection"]}
            packet = self._packet_for(profile, job, run=run, selected=selected)
            candidate = self._selected_candidate(profile, evidence["evidence"])
            if not candidate["evidence"]:
                raise ActivityBlocked("NO_RELEVANT_VERIFIED_EVIDENCE")
        else:
            packet = self._packet_for(profile, job)
            candidate = minimized_candidate({**profile, "evidence": evidence["evidence"]})
        # Bind authorization to these captured values, never a different read
        # of a profile that another process could change before serialization.
        self._authorize(run, profile=profile, packet=packet)
        # Consent covers exactly this evidence packet; graph output cannot add facts.
        if candidate != packet["candidate"]:
            raise ActivityBlocked("GRAPH_EVIDENCE_MISMATCH")
        payload = {"candidate": candidate, "job": packet["job"], **(extra or {})}
        return self.llm.structured(operation, payload, schema=schema, context_id=run["id"])

    def _render_materials(self, run, profile, job, materials):
        if not self.resume_renderer:
            return {"pdf_status": "RENDERER_NOT_CONFIGURED", "resume_markdown": "\n\n".join(c["text"] for c in materials["resume_claims"])}
        output_dir = self.data_dir / "outputs" / run["id"]
        if run.get("evidence_selection_version"):
            # A flat, run-scoped content key preserves prior versions without
            # extending Windows paths beyond the existing per-run layout.
            key = digest({"run_id": run["id"], "profile": profile["content_hash"], "job": job["content_hash"], "materials": materials})[:32]
            output_dir = self.data_dir / "outputs" / key
        rendered = self.resume_renderer(profile, job, materials, output_dir)
        if run.get("evidence_selection_version"):
            rendered = {**rendered, "storage_key": key}
        return rendered

    @staticmethod
    def _screening_answers(profile, claims):
        answers = [{"question": "What relevant experience supports your application?",
                    "answer": " ".join(c["text"] for c in claims[:2]), "evidence_ids": [c["evidence_id"] for c in claims[:2]],
                    "status": "EVIDENCE_BACKED" if claims else "NEEDS_USER_INPUT", "source": "VERIFIED_PROFILE_EVIDENCE"}]
        questions = {"us_work_authorized": "Are you legally authorized to work in the United States?",
                     "requires_sponsorship": "Will you require employer immigration sponsorship?",
                     "citizenship": "What citizenship information is explicitly required by this application?",
                     "salary_expectation": "What is your salary expectation?"}
        confirmed = profile.get("screening_facts", {})
        for key, question in questions.items():
            fact = confirmed.get(key)
            known = isinstance(fact, dict) and fact.get("verified") is True and fact.get("source") == "USER_CONFIRMED" and "value" in fact
            value = fact["value"] if known else None
            if type(value) is bool:
                value = "Yes" if value else "No"
            answers.append({"question": question, "answer": str(value) if known else None, "evidence_ids": [],
                            "status": "USER_CONFIRMED" if known else "NEEDS_USER_INPUT", "source": "USER_CONFIRMED" if known else "NOT_INFERRED"})
        relocation = profile.get("preferences", {}).get("relocation")
        answers.append({"question": "Are you open to relocation?", "answer": "Yes" if relocation is True else "No" if relocation is False else None,
                        "evidence_ids": [], "status": "PROFILE_PREFERENCE" if type(relocation) is bool else "NEEDS_USER_INPUT", "source": "PROFILE_PREFERENCE"})
        return answers

    def _execute(self, run, stage):
        if stage == "discovery_search":
            if not self.discovery:
                raise ActivityBlocked("DISCOVERY_NOT_CONFIGURED")
            payload = run.get("payload", {})
            source = payload.get("source", "company")
            metadata = {}
            if source == "manual":
                jobs = [_call(self.discovery.manual(**{k: payload[k] for k in ("url", "description", "title", "company") if k in payload}))]
            elif source == "startups":
                jobs = _call(self.discovery.startups(limit=min(int(payload.get("limit", 5)), 5)))
            elif source == "nasiko":
                query = str(payload.get("query", "")).strip()
                if not query or len(query) > 500:
                    raise ActivityBlocked("PUBLIC_RESEARCH_QUERY_REQUIRED")
                jobs = _call(self.discovery.nasiko(query, limit=max(1, min(int(payload.get("limit", 1)), 3)),
                                                    workflow_id=run["workflow_id"], activity_id="discovery_search"))
            elif source == "mail_alerts":
                if not self.mail:
                    raise ActivityBlocked("MAIL_NOT_CONFIGURED")
                result = _call(self.mail.sync_alerts(max_messages=10, days=7))
                jobs, metadata = result["jobs"], result.get("metadata", {})
            else:
                jobs = _call(self.discovery.discover_company(payload["company_id"], limit=min(int(payload.get("limit", 5)), 5), preferences=payload.get("preferences")))
            return {"jobs": self.import_jobs(jobs), "source": source, "metadata": metadata}, "DISCOVERY_COMPLETE"
        if stage == "process_mail":
            if not self.mail:
                raise ActivityBlocked("MAIL_NOT_CONFIGURED")
            applications = [self._mail_application(r) for r in self.runs() if r["kind"] == "opportunity"]
            result = _call(self.mail.sync_responses(applications, max_messages=5, days=7))
            processed = self.record_mail_events(result.get("events", []), result.get("review", []))
            return {"processed": processed, "metadata": result.get("metadata", {})}, "MAIL_COMPLETE"
        job, profile = self.job(run["job_id"]), self.profile(run["profile_id"])
        if stage == "retrieve_jd":
            if self.discovery and job.get("mode") != "FIXTURE":
                job = self.import_job(_call(self.discovery.retrieve_job(job)))
            if not job.get("description", "").strip():
                raise ActivityBlocked("FULL_JD_REQUIRED")
            if len(job["description"].encode("utf8")) > 24000:
                raise ActivityBlocked("FULL_JD_TOO_LARGE")
            return {"job": job, "complete_description": True}, "JD_RETRIEVED"
        if stage == "research_policy":
            policy = self.policy(job["company_id"])
            if self.discovery and job.get("mode") != "FIXTURE" and hasattr(self.discovery, "research_policy"):
                policy = self.save_policy(job["company_id"], _call(self.discovery.research_policy(job)))
            # Extraction is advisory only and never changes policy verification.
            source = policy.get("source_text") or policy.get("source_excerpt")
            if source and policy.get("status") != "VERIFIED":
                if len(source.encode("utf8")) > 16000:
                    raise ActivityBlocked("POLICY_SOURCE_TOO_LARGE")
                suggestion = self.llm.structured("policy_extract", {"source_text": source, "source_url": policy.get("source_url")})
                return {"policy": policy, "model_extraction": suggestion, "verified_by_model": False}, "POLICY_RESEARCHED"
            return {"policy": policy, "verified_by_model": False}, "POLICY_RESEARCHED"
        if stage == "retrieve_evidence":
            memory, history = self._graph_context(profile)
            selection = None
            if run.get("evidence_selection_version"):
                selected = self._select_evidence(profile, job, memory=memory)
                facts, selection = selected["evidence"], selected["selection"]
            else:
                facts = memory.evidence_for_candidate(profile["id"])
                # Preserve the exact legacy order, packet and paid-cache keys.
                by_id = {e["id"]: e for e in facts if e.get("verified")}
                expected = [e for e in profile.get("evidence", []) if e.get("verified")]
                if set(by_id) != {e["id"] for e in expected}:
                    raise ActivityBlocked("GRAPH_EVIDENCE_MISMATCH")
                facts = [by_id[e["id"]] for e in expected]
            contacts = memory.contacts_for_company(profile["id"], job["company_id"])
            result = {"evidence": facts, "contacts": contacts, "prior_applications": history,
                    "graph_applications": memory.applications_for_candidate(profile["id"]), "graph_policy": memory.policy_for_company(job["company_id"]),
                    "memory_mode": memory.mode, "memory_stats": memory.stats()}
            if selection is not None:
                result["selection"] = selection
            return result, "EVIDENCE_RETRIEVED"
        if stage == "analyze_fit":
            self._stage_data(run, "retrieve_jd")
            reason = self._prefilter(profile, job)
            if reason:
                return {"data": {"score": 0, "required_matches": [], "preferred_matches": [], "missing_qualifications": [],
                                 "seniority_alignment": "GAP", "summary": reason, "required_qualifications": [], "preferred_qualifications": []},
                        "mode": "LOCAL", "provider": "deterministic_prefilter", "cost_usd": 0, "cache_hit": False}, "FIT_ANALYZED"
            result = self._model(run, "fit_v2")
            return result, "FIT_ANALYZED"
        if stage == "strategy":
            fit = self._stage_data(run, "analyze_fit")
            self._stage_data(run, "research_policy")
            assessment = self._assessment(run)
            if self._prefilter(profile, job):
                return {"data": {"strategy": "SKIP", "explanation": self._prefilter(profile, job), "evidence_ids": [], "warnings": []},
                        "mode": "LOCAL", "provider": "deterministic_prefilter", "cost_usd": 0, "deterministic": assessment}, "SKIP"
            if assessment["eligibility"]["status"] == "ACKNOWLEDGED_UNCERTAINTY":
                # Human review changes the permitted manual decision, not the
                # model's knowledge or the company policy. No new paid call is
                # needed to restate an explicitly accepted uncertainty.
                return {"data": {"strategy": assessment["strategy"], "explanation": "The user reviewed this exact material version and acknowledged the recorded uncertainties for a manual application decision.",
                                  "evidence_ids": assessment["matching"]["evidence_ids"], "warnings": assessment["eligibility"]["uncertainty"]},
                        "mode": "LOCAL", "provider": "explicit_user_review", "cost_usd": 0, "deterministic": assessment}, assessment["strategy"]
            # Never transmit history or contact text as strategy context.
            safe = {"strategy": assessment["strategy"], "reasons": assessment["reasons"],
                    "matching": {"score": assessment["matching"]["score"], "evidence_ids": assessment["matching"]["evidence_ids"]}}
            policy = self.policy(job["company_id"])
            policy_context = {k: policy.get(k) for k in ("status", "application_limit", "window_days", "reapply_days", "referral_before_apply", "source_url", "excerpt")}
            facts = self._stage_data(run, "retrieve_evidence")["evidence"] if run.get("evidence_selection_version") else profile.get("evidence", [])
            verified_ids = tuple(e["id"] for e in facts if e.get("verified"))
            if run.get("evidence_selection_version"):
                safe["matching"]["evidence_ids"] = [identity for identity in safe["matching"]["evidence_ids"] if identity in verified_ids]
            schema_fields = {"evidence_ids": (list[Literal[verified_ids]], ...)} if verified_ids else {"evidence_ids": (list[str], Field(max_length=0))}
            required_referral = policy.get("status") == "VERIFIED" and policy.get("referral_before_apply") is True and run.get("referral_status") != "RECEIVED"
            if assessment["strategy"] in {"HOLD", "SKIP", "NEEDS_REVIEW"} or (required_referral and assessment["strategy"] == "REFERRAL_FIRST"):
                schema_fields["strategy"] = (Literal[assessment["strategy"]], ...)
            constrained = create_model("V2ConstrainedStrategyResult", __base__=StrategyResult, **schema_fields)
            result = self._model(run, "strategy", {"deterministic_evaluation": safe, "fit": fit["data"], "policy": policy_context, "contacts": []}, schema=constrained)
            return {**result, "deterministic": assessment}, result["data"]["strategy"]
        if stage == "tailor_resume":
            strategy = self._stage_data(run, "strategy")
            result = self._model(run, "materials", {"deterministic_evaluation": {"strategy": strategy["data"]["strategy"]}, "contacts": []})
            # Redaction may have replaced personal strings; restore exact local
            # claims by stable ID only, then validate before rendering.
            original = {e["id"]: e for e in profile.get("evidence", []) if e.get("verified")}
            claims = [{"evidence_id": c["evidence_id"], "text": original[c["evidence_id"]]["claim"]} for c in result["data"]["resume_claims"]]
            validate_resume_claims(profile, claims)
            materials = {**result["data"], "resume_claims": claims, "screening_answers": self._screening_answers(profile, claims)}
            rendered = self._render_materials(run, profile, job, materials)
            return {**result, "data": materials, "rendered": rendered}, "MATERIALS_READY"
        if stage == "outreach":
            self._stage_data(run, "tailor_resume")
            result = self._model(run, "outreach", {"contacts": []})
            facts = self._stage_data(run, "retrieve_evidence")["evidence"] if run.get("evidence_selection_version") else profile.get("evidence", [])
            claims = {e["id"]: e["claim"] for e in facts if e.get("verified")}
            contacts = self._stage_data(run, "retrieve_evidence")["contacts"]
            drafts = []
            plans = result["data"]["drafts"]
            composition_source = "MODEL_EVIDENCE_PLAN_LOCAL_RENDERING"
            if not plans and any(c.get("verified") for c in contacts):
                plans = [{"kind": "referral", "evidence_ids": list(claims)[:2], "contact_id": None}]
                composition_source = "LOCAL_VERIFIED_EVIDENCE_FALLBACK"
            intents = {"referral": "Would you be comfortable discussing a referral?", "recruiter": "Could you share the next steps in the hiring process?",
                       "hiring_manager": "I would welcome a conversation about your team's needs.", "founder": "I would welcome a conversation about contributing to your team.",
                       "followup": "I am following up on my application and would appreciate any update.", "reply": "Thank you for getting in touch. I would welcome a conversation about next steps."}
            for plan in plans:
                roles = {"recruiter": r"recruit|talent", "hiring_manager": r"manager|director|lead", "founder": r"founder|chief|ceo"}
                recipient = next((c for c in contacts if c.get("verified") and (plan["kind"] not in roles or re.search(roles[plan["kind"]], c.get("role", ""), re.I))), None)
                evidence = " ".join(claims[identity] for identity in plan["evidence_ids"])
                greeting = "Hi "+recipient["name"]+"," if recipient and recipient.get("name") else "Hello,"
                body = f"{greeting}\n\nI am interested in the {job['title']} opportunity at {job.get('company', job['company_id'])}. {evidence}\n\n{intents[plan['kind']]}\n\nThank you"
                drafts.append({"kind": plan["kind"], "subject": f"{job['title']} opportunity", "body": body,
                               "linkedin": f"Hello, I am interested in the {job['title']} opportunity. {intents[plan['kind']]}",
                               "contact_id": recipient["id"] if recipient else None, "evidence_ids": plan["evidence_ids"], "status": "DRAFT_ONLY",
                               "available_after": "APPLIED" if plan["kind"] == "followup" else "RESPONSE_RECEIVED" if plan["kind"] == "reply" else "REVIEW"})
            return {**result, "drafts": drafts, "composition_source": composition_source}, run["strategy"] if run.get("strategy") in {"HOLD", "NEEDS_REVIEW"} else "MATERIALS_READY"
        raise ActivityBlocked("UNKNOWN_STAGE")

    def _current_materials(self, run):
        if not run.get("materials_hash") or "tailor_resume" not in run["stages"]:
            raise ValueError("Prepare materials before approval")
        profile, job = self.profile(run["profile_id"]), self.job(run["job_id"])
        if run.get("material_profile_hash") != profile["content_hash"] or run.get("material_job_hash") != job["content_hash"]:
            raise ValueError("Materials are stale; reassess the current profile and job")
        return profile, job

    def approve(self, run_id, version, approved=True):
        with self._lock, self.store.transaction() as db:
            run = self.store.get(db, "run", run_id)
            if run["status"] in FINAL_STATES:
                if approved and run.get("approved_version") == version:
                    return run
                raise ValueError("A completed application cannot be approved again")
            if type(version) is not int or version != run["version"]:
                raise ValueError("Approval version is stale")
            self._current_materials(run)
            if type(approved) is not bool:
                raise ValueError("Approval must be explicit")
            run.update(approved_version=version if approved else None, approved_material_hash=self._approval_hash(run) if approved else None,
                       status="APPROVED" if approved else "CLOSED")
            self.store.put(db, "run", run_id, run)
            self._audit(db, run_id, "approved" if approved else "approval_declined", {"version": version})
            return run

    def edit_materials(self, run_id, payload):
        with self._lock:
            run = self.run(run_id)
            if run["status"] in FINAL_STATES:
                raise ValueError("Applied or closed materials are immutable")
            profile, job = self._current_materials(run)
            previous = self.artifact(run["stages"]["tailor_resume"]["result_ref"])["data"]
            materials = copy.deepcopy(previous)
            if "resume_claims" in payload:
                validate_resume_claims(profile, payload["resume_claims"])
                materials["data"]["resume_claims"] = payload["resume_claims"]
                materials["data"]["screening_answers"] = self._screening_answers(profile, payload["resume_claims"])
            if "notes" in payload:
                if not isinstance(payload["notes"], list) or not all(isinstance(x, str) for x in payload["notes"]):
                    raise ValueError("Notes must be a list of strings")
                materials["data"]["notes"] = payload["notes"]
            if set(payload) - {"resume_claims", "notes"}:
                raise ValueError("Only evidence-backed claim selections and review notes may be edited")
            if materials == previous:
                return run
            if self.resume_renderer:
                materials["rendered"] = self._render_materials(run, profile, job, materials["data"])
            with self.store.transaction() as db:
                ref = self.store.artifact(db, run_id, "edited_materials", digest(materials), {"stage": "tailor_resume", "status": "MATERIALS_READY", "data": materials, "completed_at": self.now()})
                run["stages"]["tailor_resume"]["result_ref"] = ref
                run.update(version=run["version"]+1, approved_version=None, materials_hash=digest(materials), status="MATERIALS_READY")
                self.store.put(db, "run", run_id, run)
                self._audit(db, run_id, "materials_edited", {"version": run["version"]})
            return run

    @staticmethod
    def _approval_hash(run):
        return digest({"materials": run.get("materials_hash"), "outreach": run.get("outreach_hash"),
                       "profile": run.get("material_profile_hash"), "job": run.get("material_job_hash")})

    def mark_applied(self, run_id, version, confirmation=False):
        if confirmation is not True:
            raise ValueError("Explicit confirmation of an actual manual application is required")
        with self._lock, self.store.transaction() as db:
            run = self.store.get(db, "run", run_id)
            previous = self.store.get(db, "history", run_id)
            if previous:
                if version != previous["approved_version"]:
                    raise ValueError("Application confirmation version does not match the recorded history")
                return run
            if type(version) is not int or version != run["version"] or run.get("approved_version") != version:
                raise ValueError("Approve the current material version first")
            if run.get("approved_material_hash") != self._approval_hash(run):
                raise ValueError("The reviewed material snapshot changed")
            profile, job = self._current_materials(run)
            assessment = self._assessment(run, db)
            if assessment["strategy"] not in {"APPLY_FIRST", "REFERRAL_FIRST"} or assessment["eligibility"]["status"] not in {"ELIGIBLE", "ACKNOWLEDGED_UNCERTAINTY"}:
                raise ValueError("Current policy, history or slot ranking requires review before application confirmation")
            policy = self.store.get(db, "policy", job["company_id"], {})
            if policy.get("referral_before_apply") is True and run.get("referral_status") != "RECEIVED":
                raise ValueError("A verified referral prerequisite is still outstanding")
            if job.get("mode") != "FIXTURE" and (not job.get("open_verified") or not job.get("application_url")):
                raise ValueError("A verified active employer application URL is required")
            at = self.now()
            application_mode = "FIXTURE" if job.get("mode") == "FIXTURE" else "MANUAL"
            history = {"id": run_id, "candidate_id": profile["id"], "company_id": job["company_id"], "job_id": job["id"],
                       "requisition_id": job["requisition_id"], "applied_at": at, "status": "APPLIED", "mode": application_mode,
                       "approved_version": version, "materials_hash": run["materials_hash"], "source": "USER_CONFIRMED",
                       "uncertainty_acknowledged": assessment["eligibility"].get("uncertainty", [])}
            self.store.put(db, "history", run_id, history)
            run.update(status="APPLIED", applied_at=at, application_mode=application_mode, submission_method="MANUAL", followup_status="CANCELLED" if run.get("response_received") else "SCHEDULED",
                       followup_due_at=(self.clock()+timedelta(days=profile.get("preferences", {}).get("followup_days", 5))).isoformat())
            self.store.put(db, "run", run_id, run)
            self._audit(db, run_id, "manual_application_confirmed", {"version": version, "mode": application_mode})
            return run

    def mark_referral_sent(self, run_id):
        with self._lock, self.store.transaction() as db:
            run = self.store.get(db, "run", run_id)
            if not run["stages"].get("outreach"):
                raise ValueError("Prepare and review the referral draft first")
            if run.get("referral_status") == "NOT_SENT":
                run.update(referral_status="SENT", referral_sent_at=self.now(), status="AWAITING_REFERRAL")
                self.store.put(db, "run", run_id, run)
                self._audit(db, run_id, "referral_sent_confirmed", {"transport": "MANUAL"})
            return run

    def follow_up(self, run_id):
        with self._lock, self.store.transaction() as db:
            run = self.store.get(db, "run", run_id)
            if run.get("response_received") or run.get("followup_status") == "CANCELLED":
                return self._envelope(run_id, "RESPONSE_RECEIVED")
            if run.get("followup_status") == "DRAFTED":
                return self._envelope(run_id, "FOLLOWUP_DRAFTED", run.get("followup_ref"))
            if not self.store.get(db, "history", run_id):
                raise ValueError("Follow-up requires a confirmed application")
            job = self.job(run["job_id"])
            draft = {"subject": f"Following up: {job['title']}", "body": f"Hello,\n\nI am following up on my application for {job['title']}. I would appreciate any update on next steps.\n\nThank you", "status": "DRAFT_ONLY"}
            ref = self.store.artifact(db, run_id, "followup", digest({"run": run_id}), draft)
            run.update(followup_status="DRAFTED", followup_ref=ref)
            self.store.put(db, "run", run_id, run)
            self._audit(db, run_id, "followup_drafted", {"result_ref": ref, "sent": False})
            return self._envelope(run_id, "FOLLOWUP_DRAFTED", ref)

    def _mail_application(self, run):
        job = self.job(run["job_id"])
        profile = self.profile(run["profile_id"])
        return {"id": run["id"], "run_id": run["id"], "application_id": run["id"], "company_id": job["company_id"],
                "company": job.get("company"), "requisition_id": job["requisition_id"], "title": job["title"],
                "thread_ids": run.get("thread_ids", []), "status": run["status"], "applied_at": run.get("applied_at"),
                "known_contacts": [c for c in profile.get("contacts", profile.get("known_contacts", [])) if c.get("verified") and canonical(c.get("company_id")) == job["company_id"]]}

    def mail_review(self):
        with self.store.connect() as db:
            return [json.loads(r[0]) for r in db.execute("SELECT data FROM mail_events WHERE run_id IS NULL ORDER BY event_id")]

    def resolve_mail_review(self, event_id, run_id):
        """Explicit local user matching; never infer a match from company alone."""
        with self._lock, self.store.transaction() as db:
            row = db.execute("SELECT run_id,data FROM mail_events WHERE event_id=?", (event_id,)).fetchone()
            run = self.store.get(db, "run", run_id)
            if not row or not run or run["kind"] != "opportunity":
                raise ValueError("Choose an existing review event and opportunity run")
            if row[0]:
                if row[0] != run_id:
                    raise ValueError("The event was already assigned to another application")
                return {"event_id": event_id, "run_id": run_id, "status": "MATCHED", "duplicate": True}
            event = json.loads(row[1])
            if event.get("type") == "UNKNOWN":
                raise ValueError("An unknown message type must be classified explicitly before matching")
            event.update(run_id=run_id, application_id=run_id, ambiguous=False, review_status="MATCHED", match_status="USER_CONFIRMED")
            self._apply_response(db, run, event)
            db.execute("UPDATE mail_events SET run_id=?,data=? WHERE event_id=?", (run_id, dumps(event), event_id))
            if str(event.get("type", "")).upper() != "APPLICATION_CONFIRMATION":
                name = "referral_response" if str(event.get("type", "")).upper() in {"REFERRAL_RESPONSE", "REFERRAL_REPLY"} else "response"
                ref = self.store.artifact(db, run_id, "event:"+name, digest(event), {"name": name, "run_id": run_id, "payload": event})
                self.store.put(db, "mail_outbox", ref, {"run_id": run_id, "event_name": name, "event_ref": ref})
            self._audit(db, run_id, "mail_match_confirmed", {"event_id": event_id})
            return {"event_id": event_id, "run_id": run_id, "status": "MATCHED", "duplicate": False}

    def record_mail_events(self, events, review=None):
        counts = {"processed": 0, "duplicates": 0, "review": 0}
        with self._lock, self.store.transaction() as db:
            runs = [r for r in self.store.all(db, "run") if r["kind"] == "opportunity"]
            by_id = {r["id"]: r for r in runs}
            for event in list(events)+[{**e, "ambiguous": True} for e in review or []]:
                event = copy.deepcopy(event)
                identity = str(event.get("id") or event.get("event_id") or event.get("message_id") or "")
                if not identity:
                    raise ValueError("Mail events require a stable provider or fixture message identity")
                if db.execute("SELECT 1 FROM mail_events WHERE event_id=?", (identity,)).fetchone():
                    counts["duplicates"] += 1
                    continue
                run_id = event.get("run_id") or event.get("application_id") or event.get("matched_application_id")
                if not run_id and not event.get("ambiguous"):
                    candidates = []
                    for item in runs:
                        job = self.job(item["job_id"])
                        thread_match = event.get("thread_id") and event["thread_id"] in item.get("thread_ids", [])
                        req_match = event.get("requisition_id") and event.get("company_id") and canonical(event["requisition_id"]) == canonical(job["requisition_id"]) and canonical(event["company_id"]) == job["company_id"]
                        if thread_match or req_match:
                            candidates.append(item["id"])
                    if len(candidates) == 1:
                        run_id = candidates[0]
                run = by_id.get(run_id)
                if event.get("ambiguous") or run is None:
                    run_id = None
                    counts["review"] += 1
                    event["review_status"] = "NEEDS_MATCH_REVIEW"
                else:
                    self._apply_response(db, run, event)
                    by_id[run_id] = run
                    counts["processed"] += 1
                    name = "referral_response" if str(event.get("type", "")).upper() in {"REFERRAL_RESPONSE", "REFERRAL_REPLY"} else "response"
                    if str(event.get("type", "")).upper() != "APPLICATION_CONFIRMATION":
                        ref = self.store.artifact(db, run_id, "event:"+name, digest(event), {"name": name, "run_id": run_id, "payload": event})
                        self.store.put(db, "mail_outbox", ref, {"run_id": run_id, "event_name": name, "event_ref": ref})
                db.execute("INSERT INTO mail_events VALUES(?,?,?)", (identity, run_id, dumps(event)))
        return counts

    def pending_mail_events(self):
        with self.store.connect() as db:
            return self.store.all(db, "mail_outbox")

    def acknowledge_mail_event(self, event_ref):
        with self.store.transaction() as db:
            db.execute("DELETE FROM records WHERE kind='mail_outbox' AND id=?", (event_ref,))

    def _apply_response(self, db, run, event):
        kind = str(event.get("type") or event.get("kind") or "RECRUITER_RESPONSE").upper()
        kind = {"REPLY": "RECRUITER_RESPONSE", "RECRUITER_REPLY": "RECRUITER_RESPONSE", "INTERVIEW_INVITATION": "INTERVIEW",
                "APPLICATION_RECEIPT": "APPLICATION_CONFIRMATION", "REFERRAL_REPLY": "REFERRAL_RESPONSE"}.get(kind, kind)
        if kind not in {"APPLICATION_CONFIRMATION", "REFERRAL_RESPONSE", "RECRUITER_RESPONSE", "INTERVIEW", "REJECTION", "OFFER"}:
            raise ValueError("Unsupported normalized mailbox event")
        if event.get("thread_id"):
            run["thread_ids"] = sorted(set(run.get("thread_ids", [])+[event["thread_id"]]))
        if kind == "REFERRAL_RESPONSE":
            run.update(referral_status="RECEIVED", communication_status=kind)
        elif kind == "APPLICATION_CONFIRMATION":
            # A mailbox observation is not the user's explicit manual action.
            run["communication_status"] = kind
            run["application_confirmation_observed"] = True
        else:
            run.update(response_received=True, followup_status="CANCELLED")
            try:
                event_time = parse_date(event["timestamp"]).isoformat() if event.get("timestamp") else "0001-01-01T00:00:00+00:00"
            except (ValueError, TypeError):
                event_time = "0001-01-01T00:00:00+00:00"
            order = [event_time, {"RECRUITER_RESPONSE": 0, "REJECTION": 1, "INTERVIEW": 2, "OFFER": 3}[kind], str(event.get("id") or event.get("message_id") or "")]
            if order >= run.get("latest_communication_order", ["", -1, ""]):
                run.update(communication_status=kind, latest_communication_order=order)
            if kind in {"INTERVIEW", "REJECTION", "OFFER"} and self.store.get(db, "history", run["id"]):
                if order >= run.get("latest_decisive_response_order", ["", -1, ""]):
                    run.update(status={"INTERVIEW": "INTERVIEWING", "REJECTION": "REJECTED", "OFFER": "OFFER"}[kind], latest_decisive_response_order=order)
        self.store.put(db, "run", run["id"], run)
        self._audit(db, run["id"], "mail_event", {"event_id": event.get("id") or event.get("message_id"), "type": kind, "followup_cancelled": run.get("followup_status") == "CANCELLED"})

    def persist_event(self, run_id, name, payload=None):
        allowed = {"private_consent", "resume", "referral_sent", "referral_response", "approval", "manual_applied", "response"}
        if name not in allowed or not isinstance(payload or {}, dict):
            raise ValueError("Unsupported V2 event")
        self.run(run_id)
        payload = copy.deepcopy(payload or {})
        if name not in {"response", "referral_response"} and not payload.get("id") and not payload.get("event_id"):
            payload["id"] = "intent-"+uuid.uuid4().hex
        if name in {"response", "referral_response"}:
            event = {**payload, "id": payload.get("id") or payload.get("message_id") or "manual-"+digest({"run": run_id, "name": name, "payload": payload}),
                     "run_id": run_id, "type": "REFERRAL_RESPONSE" if name == "referral_response" else payload.get("type", "RECRUITER_RESPONSE")}
            if name == "response" and event["type"].upper() in {"APPLICATION_CONFIRMATION", "REFERRAL_RESPONSE", "REFERRAL_REPLY"}:
                raise ValueError("Use a normalized response event or the separate referral response action")
            self.record_mail_events([event])
            # Reuse the exact normalized reference already in the mailbox
            # outbox, so direct intake and timer polling cannot double-wake it.
            payload = event
        with self.store.transaction() as db:
            ref = self.store.artifact(db, run_id, "event:"+name, digest(payload), {"name": name, "run_id": run_id, "payload": payload})
        return {"event_ref": ref}

    def apply_event(self, run_id, name, event_ref):
        try:
            event = self.artifact(event_ref)
            if event.get("run_id") != run_id or event.get("name") != name:
                raise ValueError("Event reference does not belong to this run and event type")
            with self.store.connect() as db:
                processed = self.store.get(db, "applied_event", event_ref)
            if processed:
                return processed
            payload = event["payload"]
            if name in {"approval", "manual_applied"}:
                current = self.run(run_id)
                strategy_record = current.get("stages", {}).get("strategy")
                strategy_stale = strategy_record and strategy_record.get("input_hash") != self._stage_hash(current, "strategy")
                if strategy_stale or current.get("material_profile_hash") != self.profile(current["profile_id"])["content_hash"] or current.get("material_job_hash") != self.job(current["job_id"])["content_hash"]:
                    return self._envelope(run_id, "REASSESS", event_ref)
            if name == "private_consent":
                self.grant_consent(run_id, payload["payload_hash"], payload["profile_version"])
                status = "REASSESS"
            elif name == "resume":
                status = "REASSESS"
            elif name == "approval":
                status = self.approve(run_id, payload["version"], payload.get("approved", True))["status"]
            elif name == "manual_applied":
                status = self.mark_applied(run_id, payload["version"], payload.get("confirmation", False))["status"]
            elif name == "referral_sent":
                status = self.mark_referral_sent(run_id)["status"]
            elif name in {"response", "referral_response"}:
                status = "REFERRAL_RECEIVED" if name == "referral_response" else "RESPONSE_RECEIVED"
            else:
                raise ValueError("Unknown event")
            envelope = self._envelope(run_id, status, event_ref)
            with self.store.transaction() as db:
                self.store.put(db, "applied_event", event_ref, envelope)
            return envelope
        except (ValueError, KeyError):
            return self._envelope(run_id, "BLOCKED", error="EVENT_REJECTED")

    def transition(self, run_id, name, deadline=None):
        if name == "followup_due":
            try:
                return self.follow_up(run_id)
            except ValueError:
                return self._envelope(run_id, "BLOCKED", error="FOLLOWUP_NOT_ELIGIBLE")
        with self._lock, self.store.transaction() as db:
            run = self.store.get(db, "run", run_id)
            if name == "response_check":
                status = "RESPONSE_RECEIVED" if run.get("response_received") else "NO_RESPONSE"
            elif name == "approval_check":
                status = "APPROVED" if run.get("approved_version") == run["version"] else "AWAITING_APPROVAL"
            elif name == "manual_applied_check":
                status = "APPLIED" if self.store.get(db, "history", run_id) else "AWAITING_MANUAL_APPLICATION"
            elif name == "referral_wait":
                status = "REFERRAL_RECEIVED" if run.get("referral_status") == "RECEIVED" else "AWAITING_REFERRAL"
                if deadline:
                    run["referral_deadline"] = parse_date(deadline).isoformat()
            elif name == "referral_timeout":
                if run.get("referral_status") != "RECEIVED":
                    run["referral_status"] = "TIMED_OUT"
                status = "REFERRAL_RECEIVED" if run["referral_status"] == "RECEIVED" else "REFERRAL_TIMED_OUT"
            elif name == "followup_wait":
                status = "RESPONSE_RECEIVED" if run.get("response_received") else "AWAITING_FOLLOWUP"
                if deadline:
                    run["followup_due_at"] = parse_date(deadline).isoformat()
                if not run.get("response_received"):
                    run["followup_status"] = "SCHEDULED"
            else:
                return self._envelope(run_id, "BLOCKED", error="UNKNOWN_TRANSITION")
            if run["status"] not in FINAL_STATES and status not in {"NO_RESPONSE", "RESPONSE_RECEIVED"}:
                run["status"] = status
            self.store.put(db, "run", run_id, run)
            self._audit(db, run_id, "workflow_transition", {"transition": name, "status": status, "deadline": deadline})
            return self._envelope(run_id, status)
