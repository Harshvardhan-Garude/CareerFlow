"""CareerFlow domain rules. Model suggestions cannot bypass these checks.

SQLite owns eligibility, approval and application status. The optional graph is
an evidence/contact retrieval projection. External effects are sandbox-only.
"""
from __future__ import annotations

import copy
import hashlib
import json
import os
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, TypedDict

from .fixtures import build_fixtures
from .storage import SandboxPortal, Store, digest, dumps

UTC = timezone.utc
TERMINAL = {"APPLIED", "INTERVIEWING", "REJECTED", "OFFER", "CLOSED"}
FROZEN = TERMINAL | {"SUBMITTING", "SUBMISSION_UNCERTAIN"}
ALLOWED_STATES = {"DISCOVERED", "EVALUATED", "SHORTLISTED", "HELD", "NEEDS_REVIEW", "AWAITING_REFERRAL_SEND",
                  "AWAITING_REFERRAL", "PREPARING_APPLICATION", "AWAITING_APPROVAL", "SUBMITTING",
                  "SUBMISSION_UNCERTAIN", "APPLIED", "INTERVIEWING", "REJECTED", "OFFER", "CLOSED"}


def utcnow():
    return datetime.now(UTC)


def parse_date(value):
    if isinstance(value, datetime):
        dt = value
    else:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    if dt.tzinfo is None:
        raise ValueError("Timestamps must include a timezone")
    return dt.astimezone(UTC)


def canonical(value):
    return " ".join(str(value).strip().casefold().split())


def job_key(job):
    return canonical(job["company_id"]) + ":" + canonical(job["requisition_id"])


def match_candidate(candidate, job):
    """An explained evidence-weighted heuristic, never a hiring probability."""
    evidence = [e for e in candidate.get("evidence", []) if e.get("verified")]
    skill_evidence: dict[str, list[str]] = {}
    for item in evidence:
        for skill in item.get("skills", []):
            skill_evidence.setdefault(canonical(skill), []).append(item["id"])
    # Unverified self-reported skills are displayed, but do not become evidence.
    required = job.get("requirements", [])
    preferred = job.get("preferred", [])
    matched = [s for s in required if canonical(s) in skill_evidence]
    preferred_matched = [s for s in preferred if canonical(s) in skill_evidence]
    missing = [s for s in required if canonical(s) not in skill_evidence]
    preferred_missing = [s for s in preferred if canonical(s) not in skill_evidence]
    levels = {"intern": 0, "junior": 1, "mid": 2, "senior": 3, "staff": 4, "principal": 5}
    wanted, actual = levels.get(canonical(job.get("seniority", "mid")), 2), levels.get(canonical(candidate.get("seniority", "mid")), 2)
    aligned = actual >= wanted
    req_score = len(matched) / len(required) if required else 0
    pref_score = len(preferred_matched) / len(preferred) if preferred else 1
    score = round(70 * req_score + 20 * pref_score + (10 if aligned else 0))
    ids = sorted({i for s in matched + preferred_matched for i in skill_evidence[canonical(s)]})
    reasons = [f"Evidence supports {len(matched)}/{len(required)} required and {len(preferred_matched)}/{len(preferred)} preferred qualifications.",
               "Seniority aligns." if aligned else "Role asks for a higher seniority than the candidate profile."]
    if not required:
        reasons.append("No structured requirements were extracted; review the full job description.")
    return {"score": score, "score_label": "Evidence-based heuristic, not a hiring probability", "mode": "LOCAL",
            "required_matches": matched, "preferred_matches": preferred_matched, "missing_requirements": missing,
            "missing_preferred": preferred_missing, "relevant_skills": matched + preferred_matched,
            "evidence_ids": ids, "matching_experience": [e for e in evidence if e["id"] in ids],
            "seniority_alignment": "ALIGNED" if aligned else "GAP", "reasons": reasons}


def evaluate_policy(candidate, job, policy, history, reservations, now, application_id=None):
    """Window convention: (now - window, now], cooldown allows equality.

    Unknown history and policy fail closed. Rejections still consume a slot.
    A reservation counts until a definitive receipt or explicit safe release.
    """
    now = parse_date(now)
    result = {"status": "ELIGIBLE", "remaining_slots": None, "used_slots": 0, "reserved_slots": 0,
              "application_limit": policy.get("application_limit"), "window_days": policy.get("window_days"),
              "reapply_days": policy.get("reapply_days"), "reasons": [], "checked_at": now.isoformat(),
              "policy_status": policy.get("status", "UNKNOWN"), "policy_mode": policy.get("mode", "UNKNOWN")}
    def fail(status, reason):
        result["status"] = status
        result["reasons"].append(reason)
    if not job.get("active", True):
        fail("INELIGIBLE", "The opening is no longer active.")
    if job.get("deadline") and parse_date(job["deadline"]) <= now:
        fail("INELIGIBLE", "The application deadline has passed.")
    if policy.get("status", "UNKNOWN").upper() != "VERIFIED":
        fail("UNKNOWN", "Company policy is unverified; unknown does not mean unrestricted.")
    if not candidate.get("history_complete", False):
        fail("UNKNOWN", "Application history is incomplete; unused slots and reapplication eligibility cannot be confirmed.")
    if policy.get("valid_until") and parse_date(policy["valid_until"]) <= now:
        fail("UNKNOWN", "Policy evidence has expired and must be verified again.")
    relevant = [h for h in history if canonical(h["company_id"]) == canonical(job["company_id"])]
    if any(parse_date(h["applied_at"]) > now for h in relevant):
        fail("UNKNOWN", "Application history contains a future submission date and needs review.")
    for h in relevant:
        if canonical(h["requisition_id"]) == canonical(job["requisition_id"]):
            cooldown = policy.get("reapply_days")
            if not cooldown or parse_date(h["applied_at"]) + timedelta(days=cooldown) > now:
                fail("INELIGIBLE", "This requisition was already submitted; the reapplication cooldown has not elapsed or no reapplication rule is verified.")
    held = [r for r in reservations if canonical(r["company_id"]) == canonical(job["company_id"]) and r["application_id"] != application_id]
    if any(canonical(r["requisition_id"]) == canonical(job["requisition_id"]) for r in held):
        fail("INELIGIBLE", "Another application attempt has reserved this requisition.")
    limit = policy.get("application_limit")
    days = policy.get("window_days")
    if limit is not None:
        if not isinstance(limit, int) or limit < 1 or not isinstance(days, int) or days < 1:
            fail("UNKNOWN", "The verified quota has invalid numeric bounds.")
        else:
            lower = now - timedelta(days=days)
            used = sum(lower < parse_date(h["applied_at"]) <= now for h in relevant)
            result.update(used_slots=used, reserved_slots=len(held), remaining_slots=max(0, limit-used-len(held)))
            if used + len(held) >= limit:
                fail("INELIGIBLE", "No application slots remain in the rolling window, including in-flight reservations.")
    if not result["reasons"]:
        result["reasons"].append("Verified policy and complete history permit this sandbox application.")
    return result


def validate_resume_claims(candidate, claims):
    evidence = {e["id"]: e for e in candidate.get("evidence", []) if e.get("verified")}
    for claim in claims:
        identifier = claim.get("evidence_id")
        if identifier not in evidence or claim.get("text") != evidence[identifier].get("claim"):
            raise ValueError("Resume claim is not supported by its exact verified evidence")
    return True


class AssessmentState(TypedDict, total=False):
    candidate: dict
    job: dict
    policy: dict
    history: list
    reservations: list
    now: str
    application_id: str
    matching: dict
    eligibility: dict


def _assessment_graph():
    from langgraph.graph import END, START, StateGraph
    graph = StateGraph(AssessmentState)
    graph.add_node("match_verified_experience", lambda s: {"matching": match_candidate(s["candidate"], s["job"])})
    graph.add_node("enforce_company_policy", lambda s: {"eligibility": evaluate_policy(s["candidate"], s["job"], s["policy"],
                   s["history"], s["reservations"], s["now"], s.get("application_id"))})
    graph.add_edge(START, "match_verified_experience")
    graph.add_edge("match_verified_experience", "enforce_company_policy")
    graph.add_edge("enforce_company_policy", END)
    return graph.compile()


class Service:
    def __init__(self, data_dir, memory=None, clock=None):
        self.data_dir = Path(data_dir)
        self.store = Store(self.data_dir / "careerflow.sqlite")
        self.portal = SandboxPortal(self.data_dir / "sandbox-portal.sqlite")
        self.memory = memory
        self.clock = clock or utcnow
        self._graph = None

    def now(self):
        return parse_date(self.clock()).isoformat()

    def _audit(self, db, app_id, event, details=None):
        db.execute("INSERT INTO audit(application_id,at,event,details) VALUES(?,?,?,?)",
                   (app_id, self.now(), event, dumps({"pid": os.getpid(), **(details or {})})))

    def audit(self, app_id, event, details=None):
        with self.store.transaction() as db:
            self._audit(db, app_id, event, details)

    def _profile(self, db):
        candidates = self.store.all(db, "candidate")
        if not candidates:
            raise ValueError("Load or import a candidate profile first")
        return candidates[0]

    def profile(self):
        with self.store.connect() as db:
            return self._profile(db)

    def _policy(self, db, company_id):
        return self.store.get(db, "policy", company_id, {"company_id": company_id, "status": "UNKNOWN", "mode": "UNKNOWN",
            "application_limit": None, "window_days": None, "reapply_days": None, "referral_before_apply": None,
            "source_url": None, "excerpt": "No verified policy found.", "verified_at": None, "confidence": "unknown"})

    def save_policy(self, company_id, policy):
        company_id = canonical(company_id)
        policy = copy.deepcopy(policy)
        policy["company_id"] = company_id
        policy["status"] = policy.get("status", "UNKNOWN").upper()
        if policy["status"] == "VERIFIED" and (not policy.get("source_url") or not policy.get("verified_at") or not policy.get("excerpt")):
            raise ValueError("Verified policies require a source, evidence excerpt and verification timestamp")
        for key in ("application_limit", "window_days", "reapply_days"):
            if policy.get(key) is not None and (not isinstance(policy[key], int) or isinstance(policy[key], bool) or policy[key] <= 0):
                raise ValueError(f"Invalid policy field: {key}")
        with self.store.transaction() as db:
            self.store.put(db, "policy", company_id, policy)
            self._audit(db, None, "policy_cached", {"company_id": company_id, "status": policy["status"], "mode": policy.get("mode")})
        self._sync_memory()
        return policy

    def seed(self):
        fixtures = build_fixtures(parse_date(self.clock()))
        with self.store.transaction() as db:
            if not self.store.all(db, "candidate"):
                profile = fixtures["candidate"]
                self.store.put(db, "candidate", profile["id"], profile)
                self._import_history(db, profile)
            for policy in fixtures["policies"]:
                if self.store.get(db, "policy", policy["company_id"]) is None:
                    self.store.put(db, "policy", policy["company_id"], policy)
            self._audit(db, None, "synthetic_seed_loaded", {"mode": "FIXTURE"})
        self._sync_memory()
        return {"candidate": self.profile(), "mode": "FIXTURE", "message": "Synthetic profile and dated policy fixtures loaded; no live candidate data."}

    def _import_history(self, db, profile):
        for item in profile.get("existing_applications", []):
            for field in ("company_id", "requisition_id", "applied_at"):
                if not item.get(field):
                    raise ValueError(f"History requires {field}")
            item = copy.deepcopy(item)
            item["company_id"] = canonical(item["company_id"])
            item["requisition_id"] = canonical(item["requisition_id"])
            item["applied_at"] = parse_date(item["applied_at"]).isoformat()
            identity = item.get("id") or digest([profile["id"], item["company_id"], item["requisition_id"], item["applied_at"]])[:24]
            db.execute("INSERT OR IGNORE INTO history VALUES(?,?,?,?,?,?)", (identity, profile["id"], item["company_id"],
                        item["requisition_id"], item["applied_at"], dumps(item)))

    def save_profile(self, data):
        with self.store.transaction() as db:
            existing = self._profile(db) if self.store.all(db, "candidate") else {"id": "demo-candidate"}
            profile = {**existing, **copy.deepcopy(data), "id": existing["id"]}
            if digest(existing) != digest(profile) and any(a["state"] in {"SUBMITTING", "SUBMISSION_UNCERTAIN"} for a in self.store.applications(db)):
                raise ValueError("Reconcile in-flight submissions before changing the candidate profile")
            ids = [e.get("id") for e in profile.get("evidence", [])]
            if any(not i for i in ids) or len(ids) != len(set(ids)):
                raise ValueError("Every evidence item needs a unique stable identifier")
            for e in profile.get("evidence", []):
                if not e.get("claim") or not isinstance(e.get("skills", []), list):
                    raise ValueError("Evidence requires a claim and a skill list")
            if not isinstance(profile.get("history_complete", False), bool):
                raise ValueError("history_complete must be a boolean")
            self.store.put(db, "candidate", profile["id"], profile)
            self._import_history(db, profile)
            if digest(existing) != digest(profile):
                for app in self.store.applications(db):
                    if app["state"] not in FROZEN:
                        app.update(version=app["version"] + 1, approved_version=None, approval=None,
                                   profile_changed=True, updated_at=self.now())
                        self.store.put_application(db, app)
                        self._audit(db, app["id"], "profile_changed_approval_invalidated", {"version": app["version"]})
        self._sync_memory()
        return profile

    def discover_fixture(self):
        jobs = build_fixtures(parse_date(self.clock()))["jobs"]
        return self.import_jobs(jobs)

    def import_jobs(self, jobs):
        added = 0
        ids = []
        with self.store.transaction() as db:
            known = {job_key(j): j for j in self.store.all(db, "job")}
            for raw in jobs:
                job = copy.deepcopy(raw)
                for field in ("company_id", "requisition_id", "title", "description", "application_url"):
                    if not job.get(field):
                        raise ValueError(f"Job requires {field}")
                job["company_id"] = canonical(job["company_id"])
                job.setdefault("requirements", [])
                job.setdefault("preferred", [])
                job.setdefault("company", job["company_id"])
                job.setdefault("mode", "UNKNOWN")
                job.setdefault("active", True)
                existing = known.get(job_key(job))
                if existing:
                    job["id"] = existing["id"]
                    # Rediscovery must not extend a fixture's original deadline.
                    if job.get("mode") == "FIXTURE":
                        job["deadline"], job["posted_at"] = existing.get("deadline"), existing.get("posted_at")
                else:
                    job.setdefault("id", "job-" + digest(job_key(job))[:20])
                    added += 1
                for date_key in ("deadline", "posted_at"):
                    if job.get(date_key):
                        job[date_key] = parse_date(job[date_key]).isoformat()
                self.store.put(db, "job", job["id"], job)
                known[job_key(job)] = job
                ids.append(job["id"])
                if existing and digest(existing) != digest(job):
                    for app in self.store.applications(db):
                        if app["job_id"] == job["id"] and app["state"] not in FROZEN:
                            app.update(version=app["version"] + 1, approved_version=None, approval=None)
                            self.store.put_application(db, app)
                            self._audit(db, app["id"], "job_changed_approval_invalidated", {"version": app["version"]})
            self._audit(db, None, "jobs_discovered", {"added": added, "seen": len(jobs), "job_ids": ids})
        self._sync_memory()
        return {"added": added, "seen": len(jobs), "job_ids": ids, "jobs": [x for x in self.opportunities() if x["id"] in ids]}

    def _context(self, db, job, app_id=None):
        profile = self._profile(db)
        history = [json.loads(r[0]) for r in db.execute("SELECT data FROM history WHERE candidate_id=?", (profile["id"],))]
        reservations = [dict(r) for r in db.execute("SELECT * FROM reservations WHERE candidate_id=?", (profile["id"],))]
        return {"candidate": profile, "job": job, "policy": self._policy(db, job["company_id"]), "history": history,
                "reservations": reservations, "now": self.now(), "application_id": app_id}

    def _assessment(self, db, job, app_id=None, graph=False):
        context = self._context(db, job, app_id)
        if graph:
            if self._graph is None:
                self._graph = _assessment_graph()
            result = self._graph.invoke(context)
            matching, eligibility = result["matching"], result["eligibility"]
        else:
            matching = match_candidate(context["candidate"], job)
            eligibility = evaluate_policy(context["candidate"], job, context["policy"], context["history"],
                                          context["reservations"], context["now"], app_id)
        contacts = [c for c in context["candidate"].get("contacts", []) if canonical(c.get("company_id", "")) == job["company_id"] and c.get("verified")]
        if self.memory is not None:
            try:
                graph_contacts = self.memory.contacts_for_company(context["candidate"]["id"], job["company_id"])
                # Graph returns only records still recognized by transactional profile.
                known_contacts = {c["id"]: c for c in contacts}
                contacts = [known_contacts[c["id"]] for c in graph_contacts if c.get("id") in known_contacts] or contacts
            except Exception:
                pass  # Graph diagnostics expose availability; SQL remains authoritative.
        referral = next((c for c in contacts if "hiring" not in canonical(c.get("role", ""))), None)
        strategy = "APPLY_FIRST"
        reasons = list(eligibility["reasons"])
        if not job.get("requirements"):
            strategy = "NEEDS_REVIEW"
            reasons.append("Required qualifications were not extracted reliably; review the full description before deciding.")
        elif matching["score"] < 45:
            strategy = "SKIP"
            reasons.append("Required experience coverage is too low for this opportunity.")
        elif eligibility["status"] == "UNKNOWN":
            strategy = "NEEDS_REVIEW"
        elif eligibility["status"] == "INELIGIBLE":
            strategy = "HOLD"
        else:
            available = eligibility["remaining_slots"]
            if available is not None:
                competitors = []
                for other in self.store.all(db, "job"):
                    if other["company_id"] != job["company_id"]:
                        continue
                    other_eligibility = evaluate_policy(context["candidate"], other, context["policy"], context["history"],
                                                         context["reservations"], context["now"], app_id)
                    if other_eligibility["status"] == "ELIGIBLE":
                        competitors.append((match_candidate(context["candidate"], other)["score"], other["id"]))
                competitors.sort(key=lambda item: (-item[0], item[1]))
                selected = [identity for score, identity in competitors[:available]]
                if job["id"] not in selected:
                    strategy = "HOLD"
                    reasons.append("Reserve the remaining company slots for higher-ranked available roles: " + ", ".join(selected))
                else:
                    reasons.append(f"Ranked among the best uses of {available} remaining company slot(s).")
            if strategy == "APPLY_FIRST":
                wait_hours = context["candidate"].get("preferences", {}).get("referral_wait_hours", 48)
                urgent = job.get("deadline") and parse_date(job["deadline"]) <= parse_date(context["now"]) + timedelta(hours=wait_hours)
                required_referral = context["policy"].get("referral_before_apply") is True
                if required_referral and not referral:
                    strategy = "NEEDS_REVIEW"
                    reasons.append("Verified policy requires a referral before applying, but no verified referral contact is known.")
                elif referral and (not urgent or required_referral):
                    strategy = "REFERRAL_FIRST"
                    reasons.append("Known employee contact is available; request a referral first. This is a strategy heuristic unless policy explicitly requires it.")
                elif urgent:
                    reasons.append("The deadline is inside the normal referral wait; applying first avoids missing it.")
                elif job.get("company_type") == "startup":
                    reasons.append("Startup strategy heuristic: apply first, then use the known hiring contact for targeted outreach.")
                else:
                    reasons.append("No employee referral is available; apply first after reviewing the materials.")
        return {"matching": matching, "fit_score": matching["score"], "eligibility": eligibility,
                "strategy": strategy, "reasons": reasons, "referral_contact": referral,
                "outreach_contact": contacts[0] if contacts else None, "mode": "LOCAL", "framework": "LangGraph" if graph else "deterministic-preview"}

    def opportunities(self):
        with self.store.connect() as db:
            apps = {a["job_id"]: a for a in self.store.applications(db)}
            result = []
            for job in self.store.all(db, "job"):
                app = apps.get(job["id"])
                evaluation = self._assessment(db, job, app["id"] if app else None)
                result.append({**job, "job": job, "evaluation": evaluation, "application": app,
                               "fit_score": evaluation["fit_score"], "strategy": evaluation["strategy"],
                               "state": app["state"] if app else "DISCOVERED", "policy": self._policy(db, job["company_id"])})
        return sorted(result, key=lambda j: (-j["fit_score"], j["id"]))

    def detail(self, job_id):
        with self.store.connect() as db:
            job = self.store.get(db, "job", job_id)
            if not job:
                raise ValueError("Job not found")
            apps = [a for a in self.store.applications(db) if a["job_id"] == job_id]
            app = apps[0] if apps else None
            result = {"job": job, "candidate": self._profile(db), "policy": self._policy(db, job["company_id"]),
                      "evaluation": self._assessment(db, job, app["id"] if app else None), "application": app}
        result["timeline"] = self.timeline(app["id"]) if app else []
        return result

    def create_application(self, job_id):
        with self.store.transaction() as db:
            profile = self._profile(db)
            job = self.store.get(db, "job", job_id)
            if not job:
                raise ValueError("Job not found")
            existing = db.execute("SELECT id FROM applications WHERE candidate_id=? AND job_id=?", (profile["id"], job_id)).fetchone()
            if existing:
                return self.store.application(db, existing[0])
            identity = uuid.uuid4().hex
            app = {"id": identity, "candidate_id": profile["id"], "job_id": job_id, "company_id": job["company_id"],
                   "requisition_id": job["requisition_id"], "workflow_id": "cf-" + identity,
                   "state": "DISCOVERED", "strategy": None, "version": 1, "approved_version": None, "approval": None,
                   "resume_markdown": "", "resume_claims": [], "outreach": None, "receipt": None,
                   "referral_status": "NOT_REQUESTED", "followup_status": "NOT_SCHEDULED", "followup_due_at": None,
                   "created_at": self.now(), "updated_at": self.now(), "mode": "SANDBOX",
                   "next_action": "Evaluate opportunity", "crash_after_submit": False}
            self.store.put_application(db, app)
            self._audit(db, identity, "application_created", {"workflow_id": app["workflow_id"], "job_id": job_id})
        self._sync_memory()
        return app

    def get_application(self, app_id):
        with self.store.connect() as db:
            return self.store.application(db, app_id)

    def reconsider(self, app_id):
        """Open a new deliberation, never replace an interrupted workflow.

        WorkflowEngine verifies the previous run is terminal, then schedules
        evaluation and preparation under this new ID as durable activities.
        """
        with self.store.transaction() as db:
            app = self.store.application(db, app_id)
            if app["state"] not in {"HELD", "NEEDS_REVIEW"}:
                raise ValueError("Only held or review-needed opportunities can be reconsidered")
            if app.get("receipt") or db.execute("SELECT 1 FROM reservations WHERE application_id=?", (app_id,)).fetchone():
                raise ValueError("An accepted or in-flight submission cannot be reconsidered")
            old_workflow_id = app["workflow_id"]
            review_number = app.get("review_number", 0) + 1
            new_workflow_id = f"cf-{app_id}-review-{review_number}"
            app.update(state="DISCOVERED", strategy=None, evaluation=None,
                       workflow_id=new_workflow_id, review_number=review_number,
                       previous_workflow_ids=app.get("previous_workflow_ids", []) + [old_workflow_id],
                       version=app["version"] + 1, approved_version=None, approval=None,
                       updated_at=self.now(), next_action="Reevaluate corrected profile, policy and availability")
            self.store.put_application(db, app)
            self._audit(db, app_id, "opportunity_reconsidered", {"previous_workflow_id": old_workflow_id,
                        "workflow_id": new_workflow_id, "review_number": review_number,
                        "reason": "New deliberation requested after correcting or reviewing information; not crash recovery."})
        self._sync_memory()
        return app

    def evaluate(self, app_id):
        with self.store.transaction() as db:
            app = self.store.application(db, app_id)
            job = self.store.get(db, "job", app["job_id"])
            evaluation = self._assessment(db, job, app_id, graph=True)
            if app["state"] not in FROZEN:
                state = {"HOLD": "HELD", "SKIP": "CLOSED", "NEEDS_REVIEW": "NEEDS_REVIEW",
                         "REFERRAL_FIRST": "SHORTLISTED", "APPLY_FIRST": "SHORTLISTED"}[evaluation["strategy"]]
                app.update(state=state, strategy=evaluation["strategy"], evaluation=evaluation,
                           referral_contact=evaluation["referral_contact"], updated_at=self.now(),
                           next_action="Review missing information" if state == "NEEDS_REVIEW" else "Review recommended strategy")
                self.store.put_application(db, app)
                self._audit(db, app_id, "opportunity_evaluated", {"strategy": app["strategy"], "fit_score": evaluation["fit_score"], "framework": "LangGraph", "model_calls": 0})
        self._sync_memory()
        return app

    def prepare(self, app_id):
        with self.store.transaction() as db:
            app = self.store.application(db, app_id)
            if app["state"] in FROZEN:
                return app
            profile = self._profile(db)
            job = self.store.get(db, "job", app["job_id"])
            evaluation = self._assessment(db, job, app_id)
            if evaluation["strategy"] in {"HOLD", "SKIP", "NEEDS_REVIEW"}:
                app.update(evaluation=evaluation, strategy=evaluation["strategy"],
                           state={"HOLD": "HELD", "SKIP": "CLOSED", "NEEDS_REVIEW": "NEEDS_REVIEW"}[evaluation["strategy"]])
                self.store.put_application(db, app)
                return app
            evidence = [e for e in profile.get("evidence", []) if e.get("verified")]
            if self.memory is not None:
                try:
                    graph_evidence = self.memory.evidence_for_candidate(profile["id"])
                    ids = {e.get("id") for e in graph_evidence}
                    graph_selected = [e for e in evidence if e["id"] in ids]
                    evidence = graph_selected or evidence
                except Exception:
                    pass
            relevant = {canonical(s) for s in job.get("requirements", []) + job.get("preferred", [])}
            evidence.sort(key=lambda e: (-len(relevant & {canonical(s) for s in e.get("skills", [])}), e["id"]))
            claims = [{"text": e["claim"], "evidence_id": e["id"]} for e in evidence]
            validate_resume_claims(profile, claims)
            resume = f"# {profile['name']}\n\nTarget: {job['title']} — {job['company']}\n\n" + "\n\n".join(
                f"## {e['title']}\n{e.get('organization', '')} · {e.get('period', '')}\n\n- {e['claim']}\n  Evidence: `{e['id']}`" for e in evidence)
            contact = evaluation.get("referral_contact") if app.get("strategy") == "REFERRAL_FIRST" else evaluation.get("outreach_contact")
            outreach = None
            if contact:
                action = "consider referring me" if app.get("strategy") == "REFERRAL_FIRST" else "share context on the role"
                first_claim = claims[0]["text"] if claims else "My verified experience is attached for your review."
                outreach = {"contact_id": contact["id"], "name": contact["name"], "to": contact.get("email"),
                    "kind": "referral" if app.get("strategy") == "REFERRAL_FIRST" else "hiring_manager",
                    "subject": f"{job['title']} — {profile['name']}",
                    "body": f"Hi {contact['name']},\n\nI’m interested in the {job['title']} role at {job['company']}. {first_claim}\n\nWould you be willing to {action}? I can share my resume and the role link: {job['application_url']}\n\nThank you,\n{profile['name']}",
                    "mode": contact.get("provenance", "USER_PROVIDED"), "status": "DRAFT", "sent_at": None,
                    "timing": "BEFORE_APPLICATION" if app.get("strategy") == "REFERRAL_FIRST" else "AFTER_APPLICATION",
                    "evidence_ids": [claims[0]["evidence_id"]] if claims else []}
            material_hash = digest([resume, claims, outreach, profile])
            previous_outreach = app.get("outreach") or {}
            if outreach and previous_outreach.get("contact_id") == outreach["contact_id"] and previous_outreach.get("sent_at"):
                outreach.update(status=previous_outreach["status"], sent_at=previous_outreach["sent_at"])
            if app.get("material_hash") != material_hash:
                app.update(version=app["version"] + 1, approved_version=None, approval=None)
            app.update(resume_markdown=resume, resume_claims=claims, outreach=outreach, material_hash=material_hash,
                       profile_hash=digest(profile), job_hash=digest(job), profile_changed=False,
                       modifications=["Selected only verified evidence.", "Reordered existing experience by relevance; no claims or metrics invented."],
                       state="AWAITING_REFERRAL_SEND" if app.get("strategy") == "REFERRAL_FIRST" and app["referral_status"] == "NOT_REQUESTED" else "AWAITING_APPROVAL",
                       updated_at=self.now(), next_action="Review materials and approve the current version")
            self.store.put_application(db, app)
            self._audit(db, app_id, "materials_prepared", {"version": app["version"], "evidence_ids": [c["evidence_id"] for c in claims], "model_calls": 0})
        self._sync_memory()
        return app

    def set_state(self, app_id, state, **fields):
        if state not in ALLOWED_STATES:
            raise ValueError("Unknown application state")
        protected = {"id", "candidate_id", "job_id", "company_id", "requisition_id", "workflow_id", "version", "approved_version", "approval", "receipt",
                     "submission_key", "submission_payload", "profile_hash", "job_hash", "resume_claims", "resume_markdown", "material_hash"}
        if protected & set(fields):
            raise ValueError("Protected application fields must use the corresponding domain operation")
        with self.store.transaction() as db:
            app = self.store.application(db, app_id)
            if state == "APPLIED" and not app.get("receipt"):
                raise ValueError("An applied state requires a verified sandbox receipt")
            if app["state"] in TERMINAL and state != app["state"]:
                raise ValueError("Terminal state changes must use a recruiter response")
            if app.get("response_received") and fields.get("followup_status") in {"PENDING", "SCHEDULED", "DUE"}:
                fields.update(followup_status="CANCELLED", followup_due_at=None, followup_deadline=None)
            app.update(fields)
            app.update(state=state, updated_at=self.now())
            self.store.put_application(db, app)
            self._audit(db, app_id, "state_changed", {"state": state, **fields})
        return app

    def approve(self, app_id, version, approved=True):
        with self.store.transaction() as db:
            app = self.store.application(db, app_id)
            if app["state"] in FROZEN:
                if approved and app.get("approved_version") == version:
                    return app
                raise ValueError("This application cannot be changed after submission starts")
            if version != app["version"]:
                raise ValueError("Stale approval: review and approve the current material version")
            if not app.get("resume_markdown"):
                raise ValueError("Prepare application materials before approval")
            if app.get("profile_hash") != digest(self._profile(db)):
                raise ValueError("The profile changed; regenerate materials before approval")
            if not approved:
                app.update(state="CLOSED", approved_version=None, approval={"approved": False, "version": version, "at": self.now()}, next_action="Application declined")
                db.execute("DELETE FROM reservations WHERE application_id=?", (app_id,))
            else:
                app.update(approved_version=version, approval={"approved": True, "version": version, "at": self.now()},
                           next_action="Ready for revalidation and sandbox submission")
            self.store.put_application(db, app)
            self._audit(db, app_id, "approval_recorded", {"approved": approved, "version": version})
        return app

    def edit_draft(self, app_id, resume_text):
        if not resume_text.strip() or len(resume_text) > 100_000:
            raise ValueError("Resume text must be between 1 and 100000 characters")
        with self.store.transaction() as db:
            app = self.store.application(db, app_id)
            if app["state"] in FROZEN:
                raise ValueError("Cannot edit materials after submission starts")
            if app["resume_markdown"] != resume_text:
                app.update(resume_markdown=resume_text, version=app["version"]+1, approved_version=None, approval=None,
                           resume_claims=[], manual_resume_edit=True, resume_provenance="USER_PROVIDED",
                           state="AWAITING_APPROVAL", updated_at=self.now(),
                           modifications=["Candidate supplied edited text. Generated evidence mapping cleared; explicit review required."],
                           next_action="Review edited text and approve the new version")
                self.store.put_application(db, app)
                self._audit(db, app_id, "draft_edited_approval_invalidated", {"version": app["version"]})
        return app

    def mark_referral_sent(self, app_id):
        with self.store.transaction() as db:
            app = self.store.application(db, app_id)
            if app.get("referral_status") in {"SENT", "RECEIVED", "TIMED_OUT"}:
                return app
            if app.get("strategy") != "REFERRAL_FIRST" or not app.get("outreach"):
                raise ValueError("No verified referral request is prepared")
            app.update(referral_status="SENT", referral_sent_at=self.now(), state="AWAITING_REFERRAL", next_action="Wait for referral response or durable timeout")
            app["outreach"].update(status="MARKED_SENT", sent_at=self.now())
            self.store.put_application(db, app)
            self._interaction(db, app_id, {"id": "referral-sent-"+app_id, "type": "referral_request", "source": "MANUAL_CONFIRMATION", "message": "User confirmed referral request sent; CareerFlow sent nothing."})
            self._audit(db, app_id, "referral_marked_sent", {"contact_id": app["outreach"]["contact_id"], "network_sends": 0})
        return app

    def referral_result(self, app_id, payload):
        with self.store.transaction() as db:
            app = self.store.application(db, app_id)
            if app["state"] in FROZEN:
                return app
            if app.get("referral_status") == "RECEIVED" or (payload is None and app.get("referral_status") == "TIMED_OUT"):
                return app
            received = payload is not None and payload.get("received", True)
            app.update(referral_status="RECEIVED" if received else "TIMED_OUT", state="AWAITING_APPROVAL", updated_at=self.now(),
                       next_action="Reassess availability and review application approval")
            self.store.put_application(db, app)
            self._interaction(db, app_id, {"id": "referral-result-"+app_id+("-received" if received else "-timeout"),
                 "type": "referral_received" if received else "referral_timeout", "source": (payload or {}).get("source", "DURABLE_TIMER"),
                 "message": (payload or {}).get("message", "Referral waiting period expired.")})
            self._audit(db, app_id, "referral_received" if received else "referral_timeout", {"source": (payload or {}).get("source", "DURABLE_TIMER")})
        return app

    def _interaction(self, db, app_id, payload):
        identity = payload.get("id") or digest([app_id, payload])[:24]
        db.execute("INSERT OR IGNORE INTO interactions VALUES(?,?,?,?)", (identity, app_id, self.now(), dumps(payload)))
        return identity

    def submit(self, app_id):
        key = "careerflow:sandbox:" + app_id
        # A receipt is an accepted effect. Reconcile it before attempting anything new.
        try:
            existing = self.portal.lookup(key)
        except Exception as exc:
            return self._uncertain(app_id, "Portal receipt lookup failed", exc)
        if existing:
            return self._record_receipt(app_id, existing, reconciled=True)
        with self.store.transaction() as db:
            app = self.store.application(db, app_id)
            if app.get("receipt"):
                return app
            if app["state"] in TERMINAL:
                raise ValueError("This application is already closed or submitted")
            profile = self._profile(db)
            job = self.store.get(db, "job", app["job_id"])
            if app.get("approved_version") != app["version"] or not (app.get("approval") or {}).get("approved"):
                raise ValueError("Explicit approval of the current material version is required")
            if app.get("profile_hash") != digest(profile) or app.get("job_hash") != digest(job):
                raise ValueError("Profile or job changed after material preparation; regenerate and approve again")
            validate_resume_claims(profile, app.get("resume_claims", []))
            evaluation = self._assessment(db, job, app_id)
            if evaluation["eligibility"]["status"] != "ELIGIBLE":
                raise ValueError("Submission blocked: " + " ".join(evaluation["eligibility"]["reasons"]))
            if evaluation["strategy"] in {"HOLD", "SKIP", "NEEDS_REVIEW"}:
                raise ValueError("Submission blocked by current strategy: " + evaluation["strategy"])
            if app.get("strategy") == "REFERRAL_FIRST" and app.get("referral_status") not in {"RECEIVED", "TIMED_OUT"}:
                raise ValueError("Referral-first application must finish its response or timeout wait")
            if self._policy(db, job["company_id"]).get("referral_before_apply") is True and app.get("referral_status") != "RECEIVED":
                raise ValueError("Verified policy requires a referral before applying")
            db.execute("INSERT OR IGNORE INTO reservations VALUES(?,?,?,?,?)", (app_id, profile["id"], job["company_id"], job["requisition_id"], self.now()))
            payload = {"candidate_id": profile["id"], "job_id": job["id"], "application_id": app_id,
                       "approved_version": app["version"], "resume_markdown": app["resume_markdown"], "mode": "SANDBOX"}
            app.update(state="SUBMITTING", submission_key=key, submission_payload=payload, updated_at=self.now(), next_action="Submit to sandbox or reconcile existing receipt")
            self.store.put_application(db, app)
            self._audit(db, app_id, "submission_reserved", {"idempotency_key": key, "version": app["version"], "remaining_slots": evaluation["eligibility"]["remaining_slots"]})
        try:
            receipt = self.portal.submit(key, payload, self.now())
        except Exception as exc:
            return self._uncertain(app_id, "Sandbox submission outcome could not be confirmed", exc)
        if app.get("crash_after_submit") and os.environ.get("CAREERFLOW_ALLOW_CRASH") == "1" and self.portal.claim_crash(key):
            self.audit(app_id, "controlled_crash_after_portal_acceptance", {"receipt_id": receipt["id"], "idempotency_key": key})
            os._exit(86)
        return self._record_receipt(app_id, receipt, reconciled=False)

    def _uncertain(self, app_id, message, exc):
        with self.store.transaction() as db:
            app = self.store.application(db, app_id)
            if app.get("receipt"):
                return app
            app.update(state="SUBMISSION_UNCERTAIN", next_action="Reconcile the existing idempotency key; do not create another application", submission_error=message)
            self.store.put_application(db, app)
            self._audit(db, app_id, "submission_uncertain", {"message": message, "error_type": type(exc).__name__})
        return app

    def reconcile(self, app_id):
        """Look up an uncertain effect; never create or retry a submission."""
        app = self.get_application(app_id)
        if app["state"] != "SUBMISSION_UNCERTAIN":
            raise ValueError("Only uncertain submissions can be reconciled")
        key = app.get("submission_key") or "careerflow:sandbox:" + app_id
        try:
            receipt = self.portal.lookup(key)
        except Exception as exc:
            return self._uncertain(app_id, "Receipt lookup failed; no new submission was attempted", exc)
        if receipt is not None:
            expected_payload = app.get("submission_payload")
            if receipt.get("idempotency_key") != key or (expected_payload is not None and receipt.get("payload_hash") != digest(expected_payload)):
                return self._uncertain(app_id, "Receipt does not match the approved submission; manual reconciliation is required", ValueError())
            if receipt.get("application_id") != app_id or receipt.get("candidate_id") != app["candidate_id"] or receipt.get("job_id") != app["job_id"]:
                return self._uncertain(app_id, "Receipt identity mismatch; no new submission was attempted", ValueError())
            return self._record_receipt(app_id, receipt, reconciled=True)
        with self.store.transaction() as db:
            current = self.store.application(db, app_id)
            if current.get("receipt"):
                return current
            current.update(state="SUBMISSION_UNCERTAIN", reconciliation_status="NOT_FOUND", updated_at=self.now(),
                           next_action="No accepted receipt found. Verify the portal outcome before considering a new attempt; no application was resubmitted.")
            self.store.put_application(db, current)
            self._audit(db, app_id, "receipt_lookup_not_found", {"idempotency_key": key, "submission_attempted": False})
        return current

    def _record_receipt(self, app_id, receipt, reconciled=False):
        with self.store.transaction() as db:
            app = self.store.application(db, app_id)
            if receipt.get("application_id") != app_id or receipt.get("candidate_id") != app["candidate_id"] or receipt.get("job_id") != app["job_id"]:
                raise ValueError("Receipt does not belong to this application")
            if app.get("receipt"):
                return app
            profile = self._profile(db)
            app.update(receipt=receipt, state="APPLIED", applied_at=receipt["accepted_at"], followup_status="SCHEDULED",
                       followup_due_at=(parse_date(receipt["accepted_at"]) + timedelta(days=profile.get("preferences", {}).get("followup_days", 5))).isoformat(),
                       updated_at=self.now(), next_action="Review post-application outreach; wait for recruiter response", reconciled=reconciled,
                       reconciliation_status="FOUND" if reconciled else "NOT_REQUIRED", submission_error=None)
            self.store.put_application(db, app)
            history = {"id": app_id, "company_id": app["company_id"], "requisition_id": app["requisition_id"], "applied_at": receipt["accepted_at"], "status": "APPLIED", "mode": "SANDBOX"}
            db.execute("INSERT OR IGNORE INTO history VALUES(?,?,?,?,?,?)", (app_id, app["candidate_id"], app["company_id"], app["requisition_id"], receipt["accepted_at"], dumps(history)))
            db.execute("DELETE FROM reservations WHERE application_id=?", (app_id,))
            self._audit(db, app_id, "receipt_reconciled" if reconciled else "sandbox_submitted", {"receipt_id": receipt["id"], "idempotency_key": receipt["idempotency_key"], "mode": "SANDBOX"})
        self._sync_memory()
        return app

    def record_response(self, app_id, payload):
        kind = canonical(payload.get("type", "reply"))
        states = {"interview": "INTERVIEWING", "interviewing": "INTERVIEWING", "rejection": "REJECTED", "rejected": "REJECTED", "offer": "OFFER", "reply": None}
        if kind not in states:
            raise ValueError("Unsupported normalized recruiter response type")
        source = payload.get("source", "SANDBOX").upper()
        if source not in {"SANDBOX", "MANUAL"}:
            raise ValueError("Only sandbox or manually supplied responses are supported")
        with self.store.transaction() as db:
            app = self.store.application(db, app_id)
            if not app.get("receipt"):
                raise ValueError("Recruiter responses require an applied application")
            identity = payload.get("id") or digest([app_id, payload])[:24]
            if db.execute("SELECT 1 FROM interactions WHERE id=?", (identity,)).fetchone():
                return app
            self._interaction(db, app_id, {**payload, "id": identity, "source": source})
            app.update(state=states[kind] or app["state"], followup_status="CANCELLED", followup_due_at=None,
                       response_received=True, updated_at=self.now(), next_action="Review recruiter response")
            self.store.put_application(db, app)
            self._audit(db, app_id, "recruiter_response_received", {"type": kind, "source": source, "followup_cancelled": True})
        self._sync_memory()
        return app

    def follow_up(self, app_id):
        with self.store.transaction() as db:
            app = self.store.application(db, app_id)
            if app.get("response_received") or app.get("followup_status") in {"CANCELLED", "DUE", "MARKED_SENT"}:
                return app
            if not app.get("receipt"):
                raise ValueError("A follow-up requires a submitted application")
            profile = self._profile(db)
            job = self.store.get(db, "job", app["job_id"])
            contact = (app.get("outreach") or {}).get("name")
            app.update(followup_status="DUE", next_action="Review follow-up draft; no message has been sent", updated_at=self.now())
            app["followup_draft"] = (f"Hi {contact},\n\nI’m following up on my application for {job['title']}. "
                 f"I’d appreciate any updates on the process. Thank you,\n{profile['name']}" if contact else None)
            self.store.put_application(db, app)
            self._audit(db, app_id, "followup_due", {"draft_available": contact is not None, "network_sends": 0})
        return app

    def timeline(self, app_id=None):
        with self.store.connect() as db:
            rows = db.execute("SELECT * FROM audit WHERE application_id=? ORDER BY seq", (app_id,)) if app_id else db.execute("SELECT * FROM audit ORDER BY seq")
            return [{"seq": r["seq"], "application_id": r["application_id"], "at": r["at"], "event": r["event"], "details": json.loads(r["details"])} for r in rows]

    def snapshot(self):
        with self.store.connect() as db:
            candidates = self.store.all(db, "candidate")
            profile = candidates[0] if candidates else None
            return {"candidate": profile, "jobs": self.store.all(db, "job"), "policies": self.store.all(db, "policy"),
                    "contacts": (profile or {}).get("contacts", []), "applications": self.store.applications(db),
                    "interactions": [{"id": r["id"], "application_id": r["application_id"], "at": r["at"], **json.loads(r["data"])} for r in db.execute("SELECT * FROM interactions")],
                    "history": [json.loads(r[0]) for r in db.execute("SELECT data FROM history")]}

    def _sync_memory(self):
        if self.memory is not None:
            try:
                self.memory.sync_snapshot(self.snapshot())
            except Exception as exc:
                # A projection error cannot roll back a submission or imply success.
                self.audit(None, "memory_projection_failed", {"error_type": type(exc).__name__})
