"""Domain and offline integration tests. No external service is mocked as LIVE."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import copy
import os
import tempfile

import pytest

from careerflow.core import Service, evaluate_policy, match_candidate, validate_resume_claims
from careerflow.storage import SandboxPortal


NOW = datetime(2026, 12, 11, 20, 0, tzinfo=timezone.utc)


@pytest.fixture
def service(tmp_path):
    service = Service(tmp_path, clock=lambda: NOW)
    service.seed()
    service.discover_fixture()
    return service


def ready(service, job_id="seedling-api", referral=False):
    app = service.create_application(job_id)
    service.evaluate(app["id"])
    app = service.prepare(app["id"])
    if referral:
        service.mark_referral_sent(app["id"])
        service.referral_result(app["id"], {"source": "SANDBOX", "received": True})
    return service.approve(app["id"], app["version"])


def policy_context(service, job_id="google-backend"):
    detail = service.detail(job_id)
    return detail["candidate"], detail["job"], detail["policy"]


def test_ranking_spends_last_slot_on_strongest_role(service):
    google = [j for j in service.opportunities() if j["company_id"] == "google"]
    assert google[0]["id"] == "google-backend"
    assert google[0]["strategy"] == "APPLY_FIRST"
    assert google[0]["evaluation"]["eligibility"]["remaining_slots"] == 1
    assert all(j["strategy"] in {"HOLD", "SKIP"} for j in google[1:])


@pytest.mark.parametrize("offset,used", [(timedelta(days=30), 0), (timedelta(days=30)-timedelta(microseconds=1), 1), (timedelta(0), 1)])
def test_window_exact_boundary(service, offset, used):
    candidate, job, policy = policy_context(service)
    history = [{"company_id": "google", "requisition_id": "OTHER", "applied_at": (NOW-offset).isoformat()}]
    result = evaluate_policy(candidate, job, policy, history, [], NOW)
    assert result["used_slots"] == used
    assert result["remaining_slots"] == 3-used


def test_window_uses_absolute_utc_time(service):
    candidate, job, policy = policy_context(service)
    history = [{"company_id": "google", "requisition_id": "OTHER", "applied_at": "2026-11-11T12:00:00-08:00"}]
    assert evaluate_policy(candidate, job, policy, history, [], NOW)["used_slots"] == 0


@pytest.mark.parametrize("age,eligible", [(89, False), (90, True), (91, True)])
def test_reapplication_cooldown(service, age, eligible):
    candidate, job, policy = policy_context(service)
    history = [{"company_id": "google", "requisition_id": job["requisition_id"], "applied_at": (NOW-timedelta(days=age)).isoformat()}]
    assert (evaluate_policy(candidate, job, policy, history, [], NOW)["status"] == "ELIGIBLE") == eligible


def test_rejection_still_counts_and_future_history_unknown(service):
    candidate, job, policy = policy_context(service)
    history = [{"company_id": "google", "requisition_id": "OTHER", "status": "REJECTED", "applied_at": (NOW-timedelta(days=1)).isoformat()}]
    assert evaluate_policy(candidate, job, policy, history, [], NOW)["used_slots"] == 1
    history[0]["applied_at"] = (NOW+timedelta(days=1)).isoformat()
    assert evaluate_policy(candidate, job, policy, history, [], NOW)["status"] == "UNKNOWN"


def test_unknown_policy_and_incomplete_history_require_review(service):
    assert service.detail("unknown-role")["evaluation"]["strategy"] == "NEEDS_REVIEW"
    service.save_profile({"history_complete": False})
    assert service.detail("google-backend")["evaluation"]["strategy"] == "NEEDS_REVIEW"
    assert service.detail("google-backend")["evaluation"]["eligibility"]["status"] == "UNKNOWN"


def test_history_company_identity_normalized(service):
    profile = service.profile()
    profile["existing_applications"].append({"id": "mixed-case-history", "company_id": " Google ",
        "requisition_id": "DEMO-OTHER", "applied_at": (NOW-timedelta(days=1)).isoformat(), "status": "APPLIED"})
    service.save_profile(profile)
    assert service.detail("google-backend")["evaluation"]["eligibility"]["remaining_slots"] == 0
    candidate, job, policy = policy_context(service)
    history = [{"company_id": "GOOGLE", "requisition_id": job["requisition_id"].lower(), "applied_at": (NOW-timedelta(days=1)).isoformat()}]
    assert evaluate_policy(candidate, job, policy, history, [], NOW)["status"] == "INELIGIBLE"


def test_unclassified_live_requirements_need_review(service):
    job = copy.deepcopy(service.detail("seedling-api")["job"])
    job.update(id="unclassified", requisition_id="unclassified", requirements=[], mode="LIVE")
    service.import_jobs([job])
    assert service.detail("unclassified")["evaluation"]["strategy"] == "NEEDS_REVIEW"


def test_dedup_company_requisition_and_idempotent_discovery(service):
    original = service.detail("seedling-api")["job"]
    duplicate = {**original, "id": "another-id", "requisition_id": original["requisition_id"].lower()}
    result = service.import_jobs([duplicate])
    assert result["added"] == 0
    assert result["job_ids"] == [original["id"]]
    assert service.discover_fixture()["added"] == 0
    assert len(service.opportunities()) == 6


def test_application_id_stable_in_db_unique_between_databases(service, tmp_path):
    one = service.create_application("seedling-api")
    two = service.create_application("seedling-api")
    assert one["id"] == two["id"]
    other = Service(tmp_path / "other", clock=lambda: NOW)
    other.seed()
    other.discover_fixture()
    assert other.create_application("seedling-api")["id"] != one["id"]


def test_referral_startup_and_deadline_strategy(service):
    assert service.detail("relay-backend")["evaluation"]["strategy"] == "REFERRAL_FIRST"
    assert service.detail("seedling-api")["evaluation"]["strategy"] == "APPLY_FIRST"
    job = service.detail("relay-backend")["job"]
    service.import_jobs([{**job, "mode": "LIVE", "deadline": (NOW+timedelta(hours=1)).isoformat()}])
    assert service.detail("relay-backend")["evaluation"]["strategy"] == "APPLY_FIRST"


def test_expired_opening_cannot_submit(service):
    app = ready(service)
    service.clock = lambda: NOW+timedelta(days=20)
    with pytest.raises(ValueError, match="deadline"):
        service.submit(app["id"])
    assert service.portal.count() == 0


def test_langgraph_evaluates_and_materials_remain_evidence_grounded(service):
    app = service.create_application("seedling-api")
    evaluated = service.evaluate(app["id"])
    assert evaluated["evaluation"]["framework"] == "LangGraph"
    prepared = service.prepare(app["id"])
    again = service.prepare(app["id"])
    assert again["version"] == prepared["version"]
    assert validate_resume_claims(service.profile(), prepared["resume_claims"])
    assert prepared["outreach"]["to"].endswith("example.test")
    bad = copy.deepcopy(prepared["resume_claims"])
    bad[0]["text"] += " Increased revenue by 100%."
    with pytest.raises(ValueError, match="evidence"):
        validate_resume_claims(service.profile(), bad)


def test_matching_ignores_unverified_self_reported_skills(service):
    profile = service.profile()
    profile["skills"].append("TensorFlow")
    job = service.detail("google-ml")["job"]
    assert "TensorFlow" in match_candidate(profile, job)["missing_requirements"]


def test_no_outreach_without_known_contact(service):
    app = service.create_application("google-backend")
    service.evaluate(app["id"])
    assert service.prepare(app["id"])["outreach"] is None


def test_approval_required_before_effect(service):
    app = service.create_application("seedling-api")
    service.evaluate(app["id"])
    service.prepare(app["id"])
    with pytest.raises(ValueError, match="Explicit approval"):
        service.submit(app["id"])
    assert service.portal.count() == 0


def test_changed_draft_invalidates_approval(service):
    app = ready(service)
    edited = service.edit_draft(app["id"], "# Candidate-reviewed private text")
    assert edited["version"] == app["version"]+1
    assert edited["approved_version"] is None
    assert edited["resume_claims"] == []
    with pytest.raises(ValueError, match="Stale approval"):
        service.approve(app["id"], app["version"])
    with pytest.raises(ValueError, match="Explicit approval"):
        service.submit(app["id"])


def test_changed_profile_invalidates_approval(service):
    app = ready(service)
    service.save_profile({"name": "Alex Updated"})
    assert service.get_application(app["id"])["approved_version"] is None
    with pytest.raises(ValueError, match="profile changed"):
        service.approve(app["id"], service.get_application(app["id"])["version"])


def test_changed_job_invalidates_approval(service):
    app = ready(service)
    job = service.detail("seedling-api")["job"]
    service.import_jobs([{**job, "description": "Changed role requirements"}])
    assert service.get_application(app["id"])["approved_version"] is None


def test_policy_revalidated_immediately_before_submission(service):
    app = ready(service, "google-backend")
    policy = service.detail("google-backend")["policy"]
    service.save_policy("google", {**policy, "application_limit": 2})
    with pytest.raises(ValueError, match="No application slots"):
        service.submit(app["id"])
    assert service.portal.count() == 0


def test_duplicate_submission_has_one_receipt_and_history_entry(service):
    app = ready(service)
    with ThreadPoolExecutor(max_workers=5) as executor:
        receipts = list(executor.map(lambda _: service.submit(app["id"])["receipt"]["id"], range(5)))
    assert len(set(receipts)) == 1
    assert service.portal.count() == 1
    assert len([h for h in service.snapshot()["history"] if h["id"] == app["id"]]) == 1


def test_competing_jobs_cannot_exceed_last_slot(service):
    # Match scores tied so both could be eligible in different evaluation snapshots.
    jobs = [j["job"] for j in service.opportunities() if j["company_id"] == "google"]
    for j in jobs:
        j.update(requirements=["Python"], preferred=[], seniority="mid")
    service.import_jobs(jobs)
    apps = []
    for job in jobs:
        app = service.create_application(job["id"])
        service.evaluate(app["id"])
        prepared = service.prepare(app["id"])
        if prepared["resume_markdown"]:
            service.approve(app["id"], prepared["version"])
        apps.append(app)
    def submit(app):
        try:
            return service.submit(app["id"])["state"]
        except ValueError:
            return "BLOCKED"
    with ThreadPoolExecutor(max_workers=3) as executor:
        results = list(executor.map(submit, apps))
    assert results.count("APPLIED") == 1
    assert service.portal.count() == 1
    assert service.detail("google-backend")["evaluation"]["eligibility"]["remaining_slots"] == 0


def test_inflight_reservation_blocks_competitor(service, monkeypatch):
    app = ready(service, "google-backend")
    def unavailable(*args, **kwargs):
        raise TimeoutError("simulated uncertain portal response")
    monkeypatch.setattr(service.portal, "submit", unavailable)
    assert service.submit(app["id"])["state"] == "SUBMISSION_UNCERTAIN"
    eligibility = service.detail("google-ml")["evaluation"]["eligibility"]
    assert eligibility["remaining_slots"] == 0
    assert eligibility["reserved_slots"] == 1
    with pytest.raises(ValueError, match="Reconcile"):
        service.save_profile({"name": "Changed during submission"})
    with pytest.raises(ValueError, match="Cannot edit"):
        service.edit_draft(app["id"], "Changed during submission")


def test_portal_payload_binding(tmp_path):
    portal = SandboxPortal(tmp_path / "portal.sqlite")
    payload = {"job_id": "j", "candidate_id": "c", "application_id": "a", "resume": "one"}
    portal.submit("key", payload, NOW.isoformat())
    with pytest.raises(ValueError, match="different application content"):
        portal.submit("key", {**payload, "resume": "two"}, NOW.isoformat())
    assert portal.count() == 1


def test_crash_after_acceptance_reconciles_without_duplicate(service, monkeypatch):
    app = ready(service)
    service.set_state(app["id"], app["state"], crash_after_submit=True)
    monkeypatch.setenv("CAREERFLOW_ALLOW_CRASH", "1")
    class Crash(BaseException):
        pass
    monkeypatch.setattr(os, "_exit", lambda code: (_ for _ in ()).throw(Crash()))
    with pytest.raises(Crash):
        service.submit(app["id"])
    assert service.get_application(app["id"])["receipt"] is None
    assert service.portal.count() == 1
    restarted = Service(service.data_dir, clock=lambda: NOW)
    recovered = restarted.submit(app["id"])
    assert recovered["state"] == "APPLIED"
    assert recovered["reconciled"] is True
    assert restarted.portal.count() == 1
    assert any(e["event"] == "receipt_reconciled" for e in restarted.timeline(app["id"]))


def test_crash_control_requires_explicit_environment(service, monkeypatch):
    monkeypatch.delenv("CAREERFLOW_ALLOW_CRASH", raising=False)
    app = ready(service)
    service.set_state(app["id"], app["state"], crash_after_submit=True)
    assert service.submit(app["id"])["state"] == "APPLIED"


@pytest.mark.parametrize("response,expected", [(None, "TIMED_OUT"), ({"received": True, "source": "SANDBOX"}, "RECEIVED")])
def test_referral_resolution_is_idempotent(service, response, expected):
    app = service.create_application("relay-backend")
    service.evaluate(app["id"])
    prepared = service.prepare(app["id"])
    assert prepared["state"] == "AWAITING_REFERRAL_SEND"
    service.mark_referral_sent(app["id"])
    service.mark_referral_sent(app["id"])
    result = service.referral_result(app["id"], response)
    assert result["referral_status"] == expected
    assert result["state"] == "AWAITING_APPROVAL"
    assert service.referral_result(app["id"], response) == result


def test_referral_required_policy_blocks_timeout(service):
    app = service.create_application("relay-backend")
    policy = service.detail("relay-backend")["policy"]
    service.save_policy("relay", {**policy, "referral_before_apply": True})
    service.evaluate(app["id"])
    prepared = service.prepare(app["id"])
    service.mark_referral_sent(app["id"])
    service.referral_result(app["id"], None)
    service.approve(app["id"], prepared["version"])
    with pytest.raises(ValueError, match="requires a referral"):
        service.submit(app["id"])


def test_preparing_again_preserves_sent_outreach(service):
    app = service.create_application("relay-backend")
    service.evaluate(app["id"])
    prepared = service.prepare(app["id"])
    service.mark_referral_sent(app["id"])
    regenerated = service.prepare(app["id"])
    assert regenerated["version"] == prepared["version"]
    assert regenerated["outreach"]["status"] == "MARKED_SENT"
    assert regenerated["outreach"]["sent_at"] is not None


def test_response_cancels_followup_and_persists_on_restart(service):
    app = ready(service)
    service.submit(app["id"])
    responded = service.record_response(app["id"], {"id": "reply-1", "type": "interview", "source": "SANDBOX", "message": "Meet the team"})
    assert responded["state"] == "INTERVIEWING"
    assert responded["followup_status"] == "CANCELLED"
    assert service.follow_up(app["id"])["followup_status"] == "CANCELLED"
    restarted = Service(service.data_dir, clock=lambda: NOW)
    assert restarted.get_application(app["id"])["state"] == "INTERVIEWING"
    assert len([i for i in restarted.snapshot()["interactions"] if i["id"] == "reply-1"]) == 1


def test_followup_draft_never_sends_a_message(service):
    app = ready(service)
    service.submit(app["id"])
    followed = service.follow_up(app["id"])
    assert followed["followup_status"] == "DUE"
    assert "Taylor Demo" in followed["followup_draft"]
    assert service.follow_up(app["id"])["followup_draft"] == followed["followup_draft"]


def test_state_updates_cannot_bypass_receipt_or_restore_cancelled_followup(service):
    app = ready(service)
    with pytest.raises(ValueError, match="receipt"):
        service.set_state(app["id"], "APPLIED")
    service.submit(app["id"])
    service.record_response(app["id"], {"type": "reply", "source": "SANDBOX"})
    late_timer = service.set_state(app["id"], "APPLIED", followup_status="PENDING", followup_due_at=NOW.isoformat())
    assert late_timer["followup_status"] == "CANCELLED"
    assert late_timer["followup_due_at"] is None


def test_seed_does_not_overwrite_private_changes(service):
    service.save_profile({"name": "User supplied name"})
    service.seed()
    assert service.profile()["name"] == "User supplied name"
    assert len(service.snapshot()["history"]) == 2


def test_reads_and_portal_operations_close_windows_file_handles():
    # TemporaryDirectory deletion on Windows fails if SQLite handles leaked.
    with tempfile.TemporaryDirectory() as directory:
        service = Service(directory, clock=lambda: NOW)
        service.seed()
        service.discover_fixture()
        app = ready(service)
        service.submit(app["id"])
        for _ in range(3):
            service.opportunities()
            service.timeline()
            service.portal.receipts()


def test_reconsider_corrected_policy_creates_new_deliberation_preserving_history(service):
    app = service.create_application("unknown-role")
    service.evaluate(app["id"])
    assert service.get_application(app["id"])["state"] == "NEEDS_REVIEW"
    old_events = service.timeline(app["id"])
    old_history = service.snapshot()["history"]
    fixture_policy = service.detail("seedling-api")["policy"]
    service.save_policy("unknown", {**fixture_policy, "id": "reviewed-unknown-policy"})
    reconsidered = service.reconsider(app["id"])
    assert reconsidered["id"] == app["id"]
    assert reconsidered["workflow_id"] == app["workflow_id"] + "-review-1"
    assert reconsidered["previous_workflow_ids"] == [app["workflow_id"]]
    assert reconsidered["state"] == "DISCOVERED"
    # These are activities in WorkflowEngine; invoke them directly in this domain test.
    service.evaluate(app["id"])
    prepared = service.prepare(app["id"])
    assert prepared["state"] == "AWAITING_APPROVAL"
    assert prepared["approved_version"] is None
    assert service.timeline(app["id"])[:len(old_events)] == old_events
    assert service.snapshot()["history"] == old_history
    assert service.portal.count() == 0


def test_reconsider_held_role_after_quota_window_moves(service):
    app = ready(service, "google-backend")
    service.submit(app["id"])
    other = service.create_application("google-ml")
    service.evaluate(other["id"])
    assert service.get_application(other["id"])["state"] == "HELD"
    # A policy correction opens the sandbox quota without changing the existing receipt.
    policy = service.detail("google-ml")["policy"]
    service.save_policy("google", {**policy, "application_limit": 5})
    reviewed = service.reconsider(other["id"])
    assert reviewed["workflow_id"] != other["workflow_id"]
    service.evaluate(other["id"])
    assert service.prepare(other["id"])["state"] == "AWAITING_APPROVAL"
    assert service.portal.count() == 1


def test_reconsider_rejects_active_and_applied_states(service):
    app = ready(service)
    old_id = app["workflow_id"]
    with pytest.raises(ValueError, match="held or review-needed"):
        service.reconsider(app["id"])
    service.submit(app["id"])
    with pytest.raises(ValueError, match="held or review-needed"):
        service.reconsider(app["id"])
    assert service.get_application(app["id"])["workflow_id"] == old_id


def test_reconcile_missing_receipt_never_submits(service, monkeypatch):
    app = ready(service)
    def unavailable(*args, **kwargs):
        raise TimeoutError("No confirmed acceptance")
    monkeypatch.setattr(service.portal, "submit", unavailable)
    service.submit(app["id"])
    monkeypatch.setattr(service.portal, "submit", lambda *args, **kwargs: pytest.fail("Reconcile must not submit"))
    result = service.reconcile(app["id"])
    assert result["state"] == "SUBMISSION_UNCERTAIN"
    assert result["reconciliation_status"] == "NOT_FOUND"
    assert result["workflow_id"] == app["workflow_id"]
    assert service.portal.count() == 0


def test_reconcile_existing_receipt_records_once_without_resubmission(service, monkeypatch):
    app = ready(service)
    original_submit = service.portal.submit
    def accept_then_timeout(key, payload, now):
        original_submit(key, payload, now)
        raise TimeoutError("Acceptance response lost")
    monkeypatch.setattr(service.portal, "submit", accept_then_timeout)
    assert service.submit(app["id"])["state"] == "SUBMISSION_UNCERTAIN"
    assert service.portal.count() == 1
    monkeypatch.setattr(service.portal, "submit", lambda *args, **kwargs: pytest.fail("Reconcile must not submit"))
    recovered = service.reconcile(app["id"])
    assert recovered["state"] == "APPLIED"
    assert recovered["reconciled"] is True
    assert recovered["workflow_id"] == app["workflow_id"]
    assert service.portal.count() == 1
    assert len([h for h in service.snapshot()["history"] if h["id"] == app["id"]]) == 1
    with pytest.raises(ValueError, match="Only uncertain"):
        service.reconcile(app["id"])


def test_reconcile_rejects_mismatched_receipt_and_lookup_failure(service, monkeypatch):
    app = ready(service)
    monkeypatch.setattr(service.portal, "submit", lambda *args, **kwargs: (_ for _ in ()).throw(TimeoutError()))
    service.submit(app["id"])
    monkeypatch.setattr(service.portal, "lookup", lambda key: {"idempotency_key": "wrong-key"})
    assert service.reconcile(app["id"])["state"] == "SUBMISSION_UNCERTAIN"
    monkeypatch.setattr(service.portal, "lookup", lambda key: (_ for _ in ()).throw(TimeoutError()))
    assert service.reconcile(app["id"])["state"] == "SUBMISSION_UNCERTAIN"
    assert service.portal.count() == 0
