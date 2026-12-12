"""V2 domain tests use fixtures, local Relate, and mocked model transports only."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import copy
import json

import pytest

from careerflow.fixtures import build_fixtures
from careerflow.llm import LLMService, ProviderOutcomeUnknown
from careerflow.llm_budget import BudgetLedger
from careerflow.memory import GraphMemory
from careerflow.v2 import V2Service, STAGES, minimized_candidate
from careerflow.v2_discovery import DiscoveryError
from careerflow.retrieval import RetrievalError
from careerflow.gmail_readonly import OAuthSetupError


NOW = datetime(2026, 12, 11, tzinfo=timezone.utc)


class MockModel:
    provider = "openai"
    model = "gpt-5.4-mini"

    def __init__(self, path):
        self.local = LLMService("offline", ledger=BudgetLedger(path))
        self.calls = []

    def structured(self, operation, payload, **kwargs):
        self.calls.append((operation, copy.deepcopy(payload)))
        return self.local.structured(operation, payload)


@pytest.fixture
def service(tmp_path):
    svc = V2Service(tmp_path/"v2", llm=MockModel(tmp_path/"mock-budget.sqlite3"),
                    memory_factory=lambda path: GraphMemory(path, mode="local"), clock=lambda: NOW)
    yield svc
    svc.close()


def setup_run(service, index=4, private=False):
    fixture = build_fixtures(NOW)
    job = {**fixture["jobs"][index], "requirements_classified": True}
    saved = service.import_job(job)
    service.save_policy(job["company_id"], next(p for p in fixture["policies"] if p["company_id"] == job["company_id"]))
    if private:
        candidate = {**fixture["candidate"], "id": "private", "name": "Private User", "email": "private@example.com", "phone": "+1 415 555 1212"}
        candidate["master_resume"] = "PRIVATE RAW TEX"
        candidate["evidence"][0]["source_span"] = [100, 200]
        service.upsert_profile(candidate, kind="private")
    return service.create_run(saved["id"], "private" if private else "synthetic")


def execute(service, run):
    for stage in STAGES:
        result = service.run_activity(run["id"], stage)
        assert result["ok"], (stage, result)
    return service.run(run["id"])


def test_vertical_slice_local_artifacts_and_cloud_envelopes(service):
    run = setup_run(service)
    results = [service.run_activity(run["id"], stage) for stage in STAGES]
    assert all(r["ok"] for r in results), results
    assert all(set(r) == {"ok", "run_id", "status", "result_ref", "error_code"} for r in results)
    cloud = json.dumps(results)
    assert "Alex" not in cloud and "Built Python" not in cloud and ".sqlite" not in cloud
    detail = service.run_detail(run["id"])
    assert detail["artifacts"]["analyze_fit"]["data"]["data"]["required_qualifications"]
    assert detail["artifacts"]["outreach"]["data"]["drafts"]
    assert detail["run"]["workflow_id"].startswith("cf-v2-")
    assert len(service.llm.calls) == 4


def test_completed_model_activities_reused_after_restart(service):
    run = execute(service, setup_run(service))
    original = run["stages"]["analyze_fit"]["result_ref"]
    service.close()
    resumed = V2Service(service.data_dir, llm=service.llm, memory_factory=lambda path: GraphMemory(path, mode="local"), clock=lambda: NOW)
    try:
        for stage in STAGES:
            result = resumed.run_activity(run["id"], stage)
            assert result["ok"], result
        assert len(service.llm.calls) == 4
        assert resumed.run(run["id"])["stages"]["analyze_fit"]["result_ref"] == original
        assert resumed.run(run["id"])["version"] == run["version"]
    finally:
        resumed.close()


def test_private_consent_exact_redaction_and_version_binding(service):
    run = setup_run(service, private=True)
    for stage in STAGES[:2]:
        assert service.run_activity(run["id"], stage)["ok"]
    blocked = service.run_activity(run["id"], "retrieve_evidence")
    assert blocked["error_code"] == "PRIVATE_CONSENT_REQUIRED"
    assert not service.llm.calls
    preview = service.consent_preview(run["id"])
    serialized = json.dumps(preview)
    assert all(secret not in serialized for secret in ("Private User", "private@example.com", "415", "PRIVATE RAW TEX", "source_span", "master_resume"))
    service.grant_consent(run["id"], preview["payload_hash"], preview["profile_version"])
    for stage in STAGES[2:]:
        assert service.run_activity(run["id"], stage)["ok"]
    sent = json.dumps(service.llm.calls)
    assert "Private User" not in sent and "private@example.com" not in sent and "source_span" not in sent
    candidate = service.profile("private")
    candidate["evidence"][0]["claim"] += " Additional reviewed fact."
    service.upsert_profile(candidate)
    with pytest.raises(ValueError, match="stale"):
        service.grant_consent(run["id"], preview["payload_hash"], preview["profile_version"])
    assert service.run_activity(run["id"], "analyze_fit")["error_code"] == "PRIVATE_CONSENT_REQUIRED"


def test_private_nasiko_is_forbidden_even_with_consent(service):
    run = setup_run(service, private=True)
    preview = service.consent_preview(run["id"])
    service.grant_consent(run["id"], preview["payload_hash"], preview["profile_version"])
    service.llm.provider = "nasiko"
    assert service.run_activity(run["id"], "analyze_fit")["error_code"] == "PRIVATE_PROVIDER_NOT_ALLOWED"
    assert not service.llm.calls


def test_private_redaction_removes_contact_mentions_inside_claims(service):
    profile = {"name": "Private User", "email": "hello@example.com", "phone": "415-555-1212", "mode": "PRIVATE", "evidence": [
        {"id": "a", "claim": "Private User built an API. Reach hello@example.com or 415-555-1212.", "verified": True, "source_span": [1, 2]}]}
    data = json.dumps(minimized_candidate(profile))
    assert all(x not in data for x in ("Private User", "hello@example.com", "415", "source_span"))


def test_job_dedup_by_requisition_and_canonical_url_preserves_provenance(service):
    first = service.import_job({"company": "Acme", "title": "Engineer", "requisition_id": "REQ-1", "url": "https://jobs.example.test/r/1?utm_source=mail", "provenance": [{"source": "mail"}]})
    second = service.import_job({"company_id": " ACME ", "title": "Engineer", "requisition_id": "req-1", "url": "https://jobs.example.test/r/1#detail", "provenance": [{"source": "employer"}]})
    assert first["id"] == second["id"]
    assert len(service.jobs()) == 1 and len(second["provenance"]) == 2
    assert second["verification_status"] == "UNVERIFIED" and not second["open_verified"]
    assert second["canonical_url"] == "https://jobs.example.test/r/1"


def test_unknown_policy_still_prepares_materials_but_never_confirms_application(service):
    run = execute(service, setup_run(service, index=5))
    assert run["strategy"] == "NEEDS_REVIEW"
    service.approve(run["id"], run["version"])
    with pytest.raises(ValueError, match="requires review"):
        service.mark_applied(run["id"], run["version"], True)
    assert service.run(run["id"])["status"] != "APPLIED"


def test_model_policy_assertion_cannot_become_verified(service):
    with pytest.raises(ValueError, match="source review"):
        service.save_policy("acme", {"status": "VERIFIED", "mode": "LIVE", "source_url": "https://acme.example.test/policy", "excerpt": "An LLM says unlimited.", "verified_at": NOW.isoformat()})
    assert service.policy("acme")["status"] == "UNKNOWN"


def test_manual_application_requires_approval_exact_version_and_confirmation(service):
    run = execute(service, setup_run(service))
    with pytest.raises(ValueError):
        service.mark_applied(run["id"], run["version"], True)
    service.approve(run["id"], run["version"])
    with pytest.raises(ValueError, match="Explicit"):
        service.mark_applied(run["id"], run["version"])
    applied = service.mark_applied(run["id"], run["version"], True)
    assert applied["status"] == "APPLIED" and applied["application_mode"] == "FIXTURE" and applied["submission_method"] == "MANUAL"
    assert service.mark_applied(run["id"], run["version"], True)["applied_at"] == applied["applied_at"]
    assert len([e for e in service.timeline(run["id"]) if e["event"] == "manual_application_confirmed"]) == 1


def test_edit_invalidates_approval_and_preserves_verified_claims(service):
    run = execute(service, setup_run(service))
    service.approve(run["id"], run["version"])
    changed = service.edit_materials(run["id"], {"notes": ["Reviewed revised selection"]})
    assert changed["version"] == run["version"]+1 and changed["approved_version"] is None
    with pytest.raises(ValueError):
        service.mark_applied(run["id"], run["version"], True)
    with pytest.raises(ValueError, match="supported"):
        service.edit_materials(run["id"], {"resume_claims": [{"evidence_id": "exp-api", "text": "Invented metric"}]})


def test_changed_profile_invalidates_materials_and_reassessment_reuses_jd(service):
    run = execute(service, setup_run(service))
    service.approve(run["id"], run["version"])
    old_jd = run["stages"]["retrieve_jd"]["result_ref"]
    candidate = service.profile()
    candidate["preferences"]["relocation"] = True
    service.upsert_profile(candidate, "synthetic")
    assert service.run(run["id"])["approved_version"] is None
    ref = service.persist_event(run["id"], "resume", {})["event_ref"]
    assert service.apply_event(run["id"], "resume", ref)["status"] == "REASSESS"
    newer = execute(service, service.run(run["id"]))
    assert newer["stages"]["retrieve_jd"]["result_ref"] == old_jd


def test_last_company_slot_is_serialized_and_best_job_wins(service):
    runs = [execute(service, setup_run(service, index=index)) for index in (0, 1, 2)]
    for run in runs:
        service.approve(run["id"], run["version"])
    def attempt(run):
        try:
            return service.mark_applied(run["id"], run["version"], True)["job_id"]
        except ValueError:
            return None
    with ThreadPoolExecutor(max_workers=3) as pool:
        winners = [x for x in pool.map(attempt, runs) if x]
    assert winners == [runs[0]["job_id"]]


def test_duplicate_mail_event_cancels_followup_once_and_wakes_opaque(service):
    run = execute(service, setup_run(service))
    service.approve(run["id"], run["version"])
    service.mark_applied(run["id"], run["version"], True)
    event = {"id": "gmail-message-1", "run_id": run["id"], "type": "INTERVIEW", "thread_id": "thread-1", "body": "PRIVATE MAIL BODY"}
    assert service.record_mail_events([event])["processed"] == 1
    assert service.record_mail_events([event])["duplicates"] == 1
    assert service.run(run["id"])["status"] == "INTERVIEWING"
    assert service.follow_up(run["id"])["status"] == "RESPONSE_RECEIVED"
    outbox = service.pending_mail_events()
    assert len(outbox) == 1 and "PRIVATE MAIL" not in json.dumps(outbox)
    service.acknowledge_mail_event(outbox[0]["event_ref"])
    assert service.pending_mail_events() == []
    assert len([e for e in service.timeline(run["id"]) if e["event"] == "mail_event"]) == 1


def test_ambiguous_company_only_mail_is_reviewed_without_state_change(service):
    first, second = setup_run(service, 0), setup_run(service, 1)
    result = service.record_mail_events([{"id": "ambiguous-1", "company_id": "google", "type": "REJECTION"}])
    assert result["review"] == 1 and service.mail_review()[0]["review_status"] == "NEEDS_MATCH_REVIEW"
    assert all(not service.run(r["id"])["response_received"] for r in (first, second))


def test_scoped_response_intake_commits_before_workflow_delivery(service):
    run = execute(service, setup_run(service))
    service.approve(run["id"], run["version"])
    service.mark_applied(run["id"], run["version"], True)
    ref = service.persist_event(run["id"], "response", {"id": "manual-response", "type": "RECRUITER_RESPONSE", "body": "private"})["event_ref"]
    assert service.run(run["id"])["followup_status"] == "CANCELLED"
    assert service.transition(run["id"], "followup_wait")["status"] == "RESPONSE_RECEIVED"
    assert service.apply_event(run["id"], "response", ref)["status"] == "RESPONSE_RECEIVED"
    assert "private" not in json.dumps(service.apply_event(run["id"], "response", ref))


def test_oversize_full_jd_blocks_without_truncation_or_model_call(service):
    run = setup_run(service)
    job = service.job(run["job_id"])
    job["description"] = "x"*25000
    service.import_job(job)
    assert service.run_activity(run["id"], "retrieve_jd")["error_code"] == "FULL_JD_TOO_LARGE"
    assert not service.llm.calls
    assert len(service.job(run["job_id"])["description"]) == 25000


def test_provider_errors_never_escape_as_cloud_error_content(service):
    run = setup_run(service)
    for stage in STAGES[:3]:
        assert service.run_activity(run["id"], stage)["ok"]
    def fail(*args, **kwargs):
        raise RuntimeError("secret credentials and private resume")
    service.llm.structured = fail
    result = service.run_activity(run["id"], "analyze_fit")
    assert result["error_code"] == "ACTIVITY_FAILED" and "secret" not in json.dumps(result)


def test_actual_relate_retrieves_evidence_without_v1_database(tmp_path):
    svc = V2Service(tmp_path/"v2", llm=LLMService("offline", ledger=BudgetLedger(tmp_path/"mock.sqlite3")), clock=lambda: NOW)
    try:
        run = setup_run(svc)
        result = svc.run_activity(run["id"], "retrieve_evidence")
        assert result["ok"], result
        data = svc.artifact(result["result_ref"])["data"]
        assert data["memory_mode"] == "relate" and len(data["evidence"]) == 3
        assert data["selection"]["provider"] == "Neo4j Relate"
        assert "edu-cs" not in data["selection"]["selected_ids"]
        assert not (tmp_path/"v2"/"careerflow.sqlite").exists()
    finally:
        svc.close()


def test_obvious_seniority_prefilter_avoids_paid_calls(service):
    run = setup_run(service)
    job = service.job(run["job_id"])
    job["title"] = "Principal Backend Engineer"
    service.import_job(job)
    for stage in STAGES[:5]:
        result = service.run_activity(run["id"], stage)
        assert result["ok"], result
    assert result["status"] == "SKIP" and not service.llm.calls


def test_stale_approval_event_reassesses_changed_profile(service):
    run = execute(service, setup_run(service))
    profile = service.profile()
    profile["evidence"][0]["claim"] += " Updated verified fact."
    service.upsert_profile(profile, "synthetic")
    ref = service.persist_event(run["id"], "approval", {"version": run["version"], "approved": True})["event_ref"]
    assert service.apply_event(run["id"], "approval", ref)["status"] == "REASSESS"


def test_direct_response_and_mail_outbox_share_identical_reference(service):
    run = setup_run(service)
    direct = service.persist_event(run["id"], "response", {"id": "unique-response", "type": "RECRUITER_RESPONSE"})
    assert service.pending_mail_events() == [{"run_id": run["id"], "event_name": "response", "event_ref": direct["event_ref"]}]


def test_screening_answers_never_infer_citizenship_or_sponsorship(service):
    run = execute(service, setup_run(service))
    materials = service.run_detail(run["id"])["artifacts"]["tailor_resume"]["data"]["data"]
    answers = materials["screening_answers"]
    assert answers[0]["status"] == "EVIDENCE_BACKED" and answers[0]["evidence_ids"]
    unknown = [a for a in answers if "citizenship" in a["question"].lower() or "sponsorship" in a["question"] or "authorized to work" in a["question"]]
    assert len(unknown) == 3 and all(a["answer"] is None and a["status"] == "NEEDS_USER_INPUT" for a in unknown)


def test_explicit_mail_review_resolution_cancels_once(service):
    run = setup_run(service)
    service.record_mail_events([], [{"id": "review-me", "type": "RECRUITER_RESPONSE", "company_id": "seedling"}])
    assert len(service.mail_review()) == 1
    assert service.resolve_mail_review("review-me", run["id"])["status"] == "MATCHED"
    assert service.mail_review() == []
    assert service.run(run["id"])["followup_status"] == "CANCELLED"
    assert service.resolve_mail_review("review-me", run["id"])["duplicate"] is True
    assert len(service.pending_mail_events()) == 1


def test_unknown_mail_classification_requires_review_not_default_response(service):
    run = setup_run(service)
    service.record_mail_events([], [{"id": "unknown-message", "type": "UNKNOWN"}])
    with pytest.raises(ValueError, match="classified"):
        service.resolve_mail_review("unknown-message", run["id"])
    assert not service.run(run["id"])["response_received"]


def test_explicit_uncertainty_ack_allows_manual_fact_without_changing_unknown_policy(service):
    run = execute(service, setup_run(service, 5))
    reviewed = service.edit_materials(run["id"], {"notes": ["Reviewed known limitations"]})
    preview = service.uncertainty_preview(run["id"])
    assert preview["can_acknowledge"] and preview["issues"] == ["UNKNOWN_POLICY"]
    service.review_uncertainty(run["id"], reviewed["version"], preview["review_hash"])
    resumed = execute(service, service.run(run["id"]))
    assert resumed["version"] == reviewed["version"]
    assert resumed["stages"]["tailor_resume"]["result_ref"] == reviewed["stages"]["tailor_resume"]["result_ref"]
    assert service.policy("unknown")["status"] == "UNKNOWN"
    service.approve(run["id"], resumed["version"])
    assert service.mark_applied(run["id"], resumed["version"], True)["status"] == "APPLIED"


def test_uncertainty_ack_cannot_override_known_quota_or_invalid_history(service):
    run = execute(service, setup_run(service, 0))
    profile = service.profile()
    profile["history_complete"] = False
    profile["existing_applications"].append({"id": "third", "company_id": "google", "requisition_id": "third", "applied_at": NOW.isoformat()})
    service.upsert_profile(profile, "synthetic")
    preview = service.uncertainty_preview(run["id"])
    assert not preview["can_acknowledge"]
    with pytest.raises(ValueError, match="cannot be overridden"):
        service.review_uncertainty(run["id"], preview["version"], preview["review_hash"])


def test_uncertainty_ack_is_invalidated_by_material_or_policy_change(service):
    run = execute(service, setup_run(service, 5))
    preview = service.uncertainty_preview(run["id"])
    service.review_uncertainty(run["id"], run["version"], preview["review_hash"])
    changed = service.edit_materials(run["id"], {"notes": ["Different reviewed version"]})
    service.approve(run["id"], changed["version"])
    with pytest.raises(ValueError, match="requires review"):
        service.mark_applied(run["id"], changed["version"], True)


def test_newest_offer_is_not_overwritten_by_older_rejection(service):
    run = execute(service, setup_run(service))
    service.approve(run["id"], run["version"])
    service.mark_applied(run["id"], run["version"], True)
    service.record_mail_events([
        {"id": "offer-new", "run_id": run["id"], "type": "OFFER", "timestamp": "2026-12-11T10:00:00+00:00"},
        {"id": "rejection-old", "run_id": run["id"], "type": "REJECTION", "timestamp": "2026-12-10T10:00:00+00:00"},
    ])
    current = service.run(run["id"])
    assert current["status"] == "OFFER" and current["communication_status"] == "OFFER"
    assert current["followup_status"] == "CANCELLED"
    assert len([e for e in service.timeline(run["id"]) if e["event"] == "mail_event"]) == 2


def test_repeated_human_resume_clicks_have_fresh_intents_but_explicit_ids_dedupe(service):
    run = setup_run(service)
    first = service.persist_event(run["id"], "resume", {})
    second = service.persist_event(run["id"], "resume", {})
    assert first["event_ref"] != second["event_ref"]
    identified = service.persist_event(run["id"], "resume", {"id": "stable-click"})
    assert service.persist_event(run["id"], "resume", {"id": "stable-click"}) == identified


def test_nasiko_discovery_is_public_query_only_and_bounded(service):
    class PublicResearch:
        def __init__(self):
            self.calls = []

        async def nasiko(self, query, **kwargs):
            self.calls.append((query, kwargs))
            return [{"company": "Public Startup", "title": "Engineer", "description": "Python role", "url": "https://jobs.example.test/public", "provider": "nasiko", "verification_status": "UNVERIFIED"}]
    provider = PublicResearch()
    service.discovery = provider
    run = service.create_batch_run("discovery", {"source": "nasiko", "query": "public US backend engineering jobs", "limit": 9})
    result = service.run_activity(run["id"], "discovery_search")
    assert result["ok"], result
    assert provider.calls == [("public US backend engineering jobs", {"limit": 3, "workflow_id": run["workflow_id"], "activity_id": "discovery_search"})]
    assert service.artifact(result["result_ref"])["data"]["jobs"][0]["open_verified"] is False


def test_v2_strategy_schema_limits_strategy_and_supplied_evidence(service):
    run = setup_run(service, 5)
    original = service.llm.structured
    schemas = []
    def record(operation, payload, **kwargs):
        if operation == "strategy":
            schemas.append(kwargs["schema"].model_json_schema())
        return original(operation, payload, **kwargs)
    service.llm.structured = record
    for stage in STAGES[:5]:
        assert service.run_activity(run["id"], stage)["ok"]
    properties = schemas[0]["properties"]
    assert properties["strategy"]["const"] == "NEEDS_REVIEW"
    assert set(properties["evidence_ids"]["items"]["enum"]) == set(service.consent_preview(run["id"])["selection"]["selected_ids"])


def test_verified_required_referral_narrows_schema_but_heuristic_remains_advisory(service):
    run = setup_run(service, 3)
    policy = service.policy("relay")
    policy["referral_before_apply"] = True
    service.save_policy("relay", policy)
    original = service.llm.structured
    seen = []
    def record(operation, payload, **kwargs):
        if operation == "strategy":
            seen.append(kwargs["schema"].model_json_schema())
        return original(operation, payload, **kwargs)
    service.llm.structured = record
    for stage in STAGES[:5]:
        assert service.run_activity(run["id"], stage)["ok"]
    assert seen[-1]["properties"]["strategy"]["const"] == "REFERRAL_FIRST"
    policy["referral_before_apply"] = False
    service.save_policy("relay", policy)
    assert service.run_activity(run["id"], "strategy")["ok"]
    assert "const" not in seen[-1]["properties"]["strategy"]


def test_changed_policy_reassesses_before_invalid_approval_version(service):
    run = execute(service, setup_run(service, 3))
    policy = service.policy("relay")
    policy["referral_before_apply"] = True
    service.save_policy("relay", policy)
    event = service.persist_event(run["id"], "approval", {"version": -1, "approved": True})
    assert service.apply_event(run["id"], "approval", event["event_ref"])["status"] == "REASSESS"
    assert service.run(run["id"])["approved_version"] is None


def test_empty_model_outreach_plan_uses_explicit_local_known_contact_fallback(service):
    original = service.llm.structured
    def empty_plan(operation, payload, **kwargs):
        result = original(operation, payload, **kwargs)
        if operation == "outreach":
            result["data"] = {"drafts": [], "notes": ["No addressed model draft"]}
        return result
    service.llm.structured = empty_plan
    run = execute(service, setup_run(service, 3))
    outreach = service.run_detail(run["id"])["artifacts"]["outreach"]["data"]
    assert outreach["data"]["drafts"] == []
    assert outreach["composition_source"] == "LOCAL_VERIFIED_EVIDENCE_FALLBACK"
    assert outreach["drafts"][0]["contact_id"] == "contact-relay"
    assert len(service.llm.calls) == 4


def test_mail_alert_without_public_jd_never_reaches_model(service):
    job = service.import_job({"company": "Mail extracted company", "title": "Mail extracted title", "provider": "linkedin_alert", "mode": "LIVE",
                              "description": "", "url": "https://www.linkedin.com/jobs/view/123456", "verification_status": "UNVERIFIED"})
    run = service.create_run(job["id"])
    assert service.run_activity(run["id"], "retrieve_jd")["error_code"] == "FULL_JD_REQUIRED"
    assert not service.run_activity(run["id"], "analyze_fit")["ok"]
    assert not service.llm.calls


@pytest.mark.parametrize("exception,expected", [
    (RetrievalError("connector_authorization_required"), "CONNECTOR_AUTHORIZATION_REQUIRED"),
    (DiscoveryError("CREDITS_EXHAUSTED"), "CREDITS_EXHAUSTED"),
    (OAuthSetupError("TOKEN_MISSING"), "TOKEN_MISSING"),
    (DiscoveryError("private context must not escape"), "PROVIDER_FAILED"),
])
def test_known_provider_fixed_codes_are_safe_actionable_blocks(service, exception, expected):
    class Unavailable:
        async def discover_company(self, *args, **kwargs):
            raise exception
    service.discovery = Unavailable()
    run = service.create_batch_run("discovery", {"company_id": "public-company"})
    result = service.run_activity(run["id"], "discovery_search")
    assert result["error_code"] == expected
    assert "private context" not in json.dumps(result)


def test_unrecognized_exception_code_is_not_propagated(service):
    class UntrustedError(RuntimeError):
        code = "PRIVATE_VALUE_MUST_NOT_ESCAPE"
    class Unavailable:
        async def discover_company(self, *args, **kwargs):
            raise UntrustedError("private error payload")
    service.discovery = Unavailable()
    run = service.create_batch_run("discovery", {"company_id": "public-company"})
    result = service.run_activity(run["id"], "discovery_search")
    assert result["error_code"] == "ACTIVITY_FAILED"
    assert "PRIVATE_VALUE" not in json.dumps(result)
