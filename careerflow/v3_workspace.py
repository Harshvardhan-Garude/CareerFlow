"""Read models for the daily workspace; demo output is allowlisted server-side."""
from __future__ import annotations

from datetime import datetime, timezone


PUBLIC_JOB_FIELDS = ("id", "title", "company", "company_id", "location", "application_url",
                     "verification_status", "provider", "last_seen_at")


def _next_action(run):
    if not run:
        return "Review evidence for analysis"
    if run.get("error_code") == "PRIVATE_CONSENT_REQUIRED" or run.get("status") == "AWAITING_CONSENT":
        return "Review the exact evidence packet"
    if run.get("status") == "INTERVIEWING":
        return "Review the interview response"
    if run.get("status") in {"REJECTED", "CLOSED", "OFFER"}:
        return "Review outcome"
    if run.get("referral_status") == "WAITING":
        return "Waiting for your referral"
    if run.get("followup_status") == "DUE":
        return "Review your follow-up draft"
    if run.get("status") == "APPLIED":
        return "Awaiting a response"
    if run.get("approved_version") == run.get("version"):
        return "Apply manually, then confirm"
    return "Review preparation and next steps"


def dashboard(service, discovery, *, demo=False):
    """Never read private profiles, mailbox or batch results for a public demo."""
    profile_id = "synthetic" if demo else "private"
    profile = service.profile(profile_id)
    runs = [r for r in service.runs() if r.get("profile_id") == profile_id and r.get("kind") == "opportunity"]
    by_job = {r["job_id"]: r for r in runs}
    latest = None
    if demo:
        # A synthetic run may reference a mutable job later enriched from private
        # mail. Only its preserved public retrieval artifact is safe to display.
        rows = []
        for run in runs:
            ref = run.get("stages", {}).get("retrieve_jd", {}).get("result_ref")
            if not ref:
                continue
            artifact = service.artifact(ref)
            job = artifact.get("data", artifact)
            if isinstance(job, dict) and isinstance(job.get("job"), dict):
                job = job["job"]
            if not isinstance(job, dict) or not job.get("title"):
                continue
            if job.get("verification_status") not in {"OPEN_VERIFIED", "FIXTURE"}:
                continue
            job = {key: job.get(key) for key in PUBLIC_JOB_FIELDS}
            job["id"] = run["job_id"]
            rows.append({"job_id": run["job_id"], "job": job, "status": "RECORDED_SYNTHETIC",
                         "reasons": ["Recorded verification using synthetic candidate evidence"], "gaps": []})
    else:
        batches = [b for b in discovery.batches() if b.get("profile_id") == profile_id]
        rows, seen = [], set()
        if batches:
            ordered = sorted(batches, key=lambda b: b.get("created_at", ""), reverse=True)
            latest = ordered[0]
            # An empty or failed new batch must not erase earlier useful work.
            for batch in ordered:
                for row in discovery.shortlist(batch["id"]):
                    identity = row.get("job_id", row["job"].get("id"))
                    if identity not in seen:
                        seen.add(identity)
                        current = service.job(identity)
                        eligible = discovery.eligible_for_shortlist(current,profile) if hasattr(discovery,"eligible_for_shortlist") else discovery._is_verified(current)
                        if eligible:
                            rows.append({**row, "job": current})
            rows = rows[:10]
    cards = []
    for row in rows:
        job = row["job"]
        run = by_job.get(row.get("job_id", job.get("id")))
        card = {key: row.get(key) for key in ("job_id", "score", "reasons", "gaps", "seniority_fit", "location_fit", "status", "urgency", "new_since_previous", "eligibility_flags", "freshness", "resume_track", "shortlist_origin", "requires_human_review")}
        card["job"] = {key: job.get(key) for key in PUBLIC_JOB_FIELDS}
        if not demo:
            card["job"].update({key: job.get(key) for key in ("posted_at","first_discovered_at","retrieved_at","provenance","eligibility_indicators")})
            card["job"]["first_discovered_at"] = card["job"].get("first_discovered_at") or row.get("first_discovered_at")
        card.update(run_id=run["id"] if run else None, run_status=run.get("status") if run else None,
                    next_action=_next_action(run), policy_status="UNKNOWN", pdf_ready=False)
        if not demo:
            policy = service.policy(job.get("company_id", ""))
            card["policy_status"] = policy.get("status", "UNKNOWN")
            card["policy"] = {key: policy.get(key) for key in ("application_limit", "window_days", "reapply_days", "referral_before_apply", "source_url")}
        if run:
            artifacts = service.run_detail(run["id"])["artifacts"] if not demo else {
                name: service.artifact(record["result_ref"]) for name, record in run.get("stages", {}).items()
                if record.get("result_ref") and name in {"analyze_fit", "tailor_resume", "strategy"}}
            fit = artifacts.get("analyze_fit", {}).get("data", {})
            card["ai_fit"] = fit.get("data", {}).get("score")
            material = artifacts.get("tailor_resume", {}).get("data", {})
            card["pdf_ready"] = material.get("rendered", {}).get("pdf_status") == "COMPILED"
            card["strategy"] = run.get("strategy")
        cards.append(card)
    attention = [{"run_id": r["id"], "status": r["status"], "next_action": _next_action(r),
                  "referral_status": r.get("referral_status"), "followup_status": r.get("followup_status"),
                  "workflow_id": r["workflow_id"]} for r in runs]
    for item in attention:
        card = next((c for c in cards if c.get("run_id") == item["run_id"]), None)
        job = card["job"] if card else {} if demo else service.job(next(r["job_id"] for r in runs if r["id"] == item["run_id"]))
        item.update(company=job.get("company"), title=job.get("title"))
    return {"mode": "SYNTHETIC_DEMO" if demo else "PRIVATE", "profile_id": profile_id,
            "profile": {"kind": profile["kind"], "version": profile["version"],
                        "verified_fact_count": sum(bool(e.get("verified")) for e in profile.get("evidence", []))},
            "opportunities": cards, "attention": attention, "batch": latest,
            "mail_review": [] if demo else service.mail_review(),
            "watchlist": [] if demo else [{k: c.get(k) for k in ("id", "name", "ats")} for c in service.discovery.watchlist()],
            "schedule": {"enabled": False, "time": "10:00", "timezone": "America/Los_Angeles",
                         "status": "NOT_ENABLED", "requires": "A separately approved schedule and unattended spending policy"},
            "checked_at": datetime.now(timezone.utc).isoformat(),
            "privacy": "Synthetic records only; no mailbox or private candidate fields" if demo else "Local private workspace; private model use requires per-opportunity approval"}


def demo_detail(service, discovery, run_id):
    """A separate HTTP projection: private fields never reach the demo browser."""
    allowed = dashboard(service, discovery, demo=True)
    card = next((row for row in allowed["opportunities"] if row.get("run_id") == run_id), None)
    if card is None:
        raise KeyError("Run is outside the synthetic demonstration")
    run = service.run(run_id)
    safe_run = {key: run.get(key) for key in ("id", "workflow_id", "status", "version", "strategy")}
    safe_run["stages"] = {name: {"status": value.get("status")} for name, value in run.get("stages", {}).items()}
    artifacts = {}
    fit_ref = run.get("stages", {}).get("analyze_fit", {}).get("result_ref")
    if fit_ref:
        fit = service.artifact(fit_ref).get("data", {}).get("data", {})
        artifacts["analyze_fit"] = {"data": {"data": {key: fit.get(key) for key in ("score", "summary", "missing_qualifications")}}}
    material_ref = run.get("stages", {}).get("tailor_resume", {}).get("result_ref")
    if material_ref:
        material = service.artifact(material_ref).get("data", {})
        compiled = material.get("rendered", {}).get("pdf_status") == "COMPILED"
        artifacts["tailor_resume"] = {"data": {"rendered": {"pdf_status": "COMPILED" if compiled else "UNAVAILABLE",
            "pdf_path": "AVAILABLE" if compiled else None, "changes": ["Existing synthetic evidence-based document"]}}}
    return {"run": safe_run, "job": card["job"], "profile": {"kind": "synthetic"}, "artifacts": artifacts}
