"""Synthetic-only V3 evidence/consent tests, including the actual Relate engine."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
import copy
import json
import threading

import pytest

from careerflow.evidence_selection import SELECTION_VERSION
from careerflow.llm import LLMService
from careerflow.llm_budget import BudgetLedger
from careerflow.memory import GraphMemory
from careerflow.storage import digest
from careerflow.v2 import ActivityBlocked, V2Service, STAGES, minimized_candidate


NOW = datetime(2026, 12, 11, tzinfo=timezone.utc)


def profile():
    facts = [
        {"id": "backend", "kind": "employment", "title": "Backend", "claim": "Built Python APIs and PostgreSQL services.", "skills": ["Python", "REST APIs", "PostgreSQL"], "verified": True},
        {"id": "frontend", "kind": "project", "title": "Web interface", "claim": "Created React interfaces with TypeScript accessibility tests.", "skills": ["React", "TypeScript"], "verified": True},
        {"id": "database", "kind": "employment", "title": "Data", "claim": "Optimized PostgreSQL queries and database reliability.", "skills": ["PostgreSQL", "SQL"], "verified": True},
        {"id": "unsupported", "kind": "project", "claim": "Claimed Python experience without verification.", "skills": ["Python"], "verified": False},
    ] + [{"id": f"other-{i}", "kind": "achievement", "claim": f"Prepared pastries for culinary event {i}.", "skills": ["Baking"], "verified": True} for i in range(10)]
    return {"id": "private", "name": "Private Example", "email": "private@example.test", "mode": "PRIVATE", "years_experience": 3,
            "years_experience_is_lower_bound": True, "experience_source": "USER_STATED_V3_BRIEF", "seniority": "mid",
            "skills": ["Python", "React", "PostgreSQL", "UnsubstantiatedSkill"], "evidence": facts, "history_complete": True,
            "source_path": "never-transmit.tex", "contacts": [], "preferences": {}}


def job(identity="backend", frontend=False):
    return {"id": identity, "company_id": "fixture", "company": "Fixture", "title": "Frontend Engineer" if frontend else "Backend Engineer",
            "requisition_id": identity, "description": "Required React and TypeScript interfaces." if frontend else "Required Python APIs, PostgreSQL queries and database reliability.",
            "requirements": ["React", "TypeScript"] if frontend else ["Python", "REST APIs", "PostgreSQL"], "preferred": [],
            "application_url": f"https://example.test/{identity}", "requirements_classified": True, "mode": "FIXTURE", "active": True}


class MockModel:
    provider = "openai"
    model = "gpt-5.4-mini"

    def __init__(self, path):
        self.calls = []
        self.offline = LLMService("offline", ledger=BudgetLedger(path))

    def structured(self, operation, payload, **kwargs):
        self.calls.append((operation, copy.deepcopy(payload)))
        return self.offline.structured(operation, payload)


@pytest.fixture
def service(tmp_path):
    svc = V2Service(tmp_path / "v2", llm=MockModel(tmp_path / "mock-budget.sqlite3"),
                    memory_factory=lambda path: GraphMemory(path, "local"), clock=lambda: NOW)
    svc.upsert_profile(profile())
    yield svc
    svc.close()


def run_for(svc, value=None):
    saved = svc.import_job(value or job())
    return svc.create_run(saved["id"], "private")


def consent(svc, run_id):
    preview = svc.consent_preview(run_id)
    svc.grant_consent(run_id, preview["payload_hash"], preview["profile_version"])
    return preview


def execute(svc, run_id):
    for stage in STAGES:
        result = svc.run_activity(run_id, stage)
        assert result["ok"], (stage, result)
    return svc.run(run_id)


def test_actual_relate_job_paths_select_different_verified_facts_and_survive_reopen(tmp_path):
    path = tmp_path / "graph.rl"
    memory = GraphMemory(path)
    try:
        memory.sync_snapshot({"candidate": profile(), "jobs": [job(), job("frontend", True)]})
        # Poisoning a JSON snapshot must not supply native-mode results.
        memory._snapshot = {"candidate": {"id": "private", "evidence": []}, "jobs": []}
        backend = memory.evidence_for_job("private", "backend")
        frontend = memory.evidence_for_job("private", "frontend")
        assert backend["selection"]["selected_ids"] == ["backend", "database"]
        assert frontend["selection"]["selected_ids"] == ["frontend"]
        assert backend["selection"]["provider"] == "Neo4j Relate"
        assert all("JOB_SKILL_RELATIONSHIP" in r["reason_codes"] for r in backend["selection"]["reasons"])
        assert backend["selection"]["omitted_count"] == 11
        assert memory.evidence_for_job("someone-else", "backend")["evidence"] == []
    finally:
        memory.close()
    reopened = GraphMemory(path)
    try:
        assert reopened.evidence_for_job("private", "backend") == backend
        with pytest.raises(ValueError, match="absent"):
            reopened.evidence_for_job("private", "missing")
        # Removing job-to-skill paths changes the ranking reasons/weights;
        # native retrieval is contributing, not merely reporting a provider label.
        reopened._run(lambda: reopened._conn.execute("MATCH (:Job {key: $job})-[r:USES_SKILL]->() DELETE r", {"job": "Job:backend"}))
        disconnected = reopened.evidence_for_job("private", "backend")
        assert all("JOB_SKILL_RELATIONSHIP" not in r["reason_codes"] for r in disconnected["selection"]["reasons"])
        assert disconnected["selection"]["reasons"][0]["score"] < backend["selection"]["reasons"][0]["score"]
    finally:
        reopened.close()


def test_selection_is_bounded_stable_and_does_not_pad_empty_matches(tmp_path):
    memory = GraphMemory(tmp_path / "projection", "local")
    try:
        p = profile()
        p["evidence"] += [{"id": f"python-{i:02}", "claim": "Built Python tools.", "skills": ["Python"], "verified": True} for i in range(12)]
        memory.sync_snapshot({"candidate": p, "jobs": [job()]})
        first = memory.evidence_for_job("private", "backend")
        assert first["selection"]["selected_count"] == 8
        p["evidence"].reverse()
        memory.sync_snapshot({"candidate": p, "jobs": [job()]})
        assert memory.evidence_for_job("private", "backend") == first
        unrelated = {**job("unrelated"), "title": "Maritime Navigator", "description": "Ocean navigation.", "requirements": ["Navigation"]}
        memory.sync_snapshot({"candidate": p, "jobs": [unrelated]})
        empty = memory.evidence_for_job("private", "unrelated")
        assert empty["evidence"] == [] and empty["selection"]["empty_reason"] == "NO_VERIFIED_JOB_MATCH"
    finally:
        memory.close()


def test_exact_selected_preview_is_what_every_model_operation_receives(service):
    run = run_for(service)
    assert run["wait_seconds"] == {"referral": 172800, "followup": 604800}
    for stage in STAGES[:2]:
        assert service.run_activity(run["id"], stage)["ok"]
    assert service.run_activity(run["id"], "retrieve_evidence")["error_code"] == "PRIVATE_CONSENT_REQUIRED"
    assert service.llm.calls == []
    preview = consent(service, run["id"])
    assert preview["selection"]["selected_ids"] == ["backend", "database"]
    candidate = preview["preview"]["candidate"]
    assert candidate["years_experience"] == 3 and candidate["years_experience_is_lower_bound"] is True
    assert candidate["experience_source"] == "USER_STATED_V3_BRIEF"
    assert "React" not in candidate["skills"] and "UnsubstantiatedSkill" not in candidate["skills"]
    serialized = json.dumps(preview)
    assert all(value not in serialized for value in ("Private Example", "private@example.test", "never-transmit.tex", "Prepared pastries", "source_span"))
    execute(service, run["id"])
    assert len(service.llm.calls) == 4
    for operation, payload in service.llm.calls:
        assert payload["candidate"] == candidate
        assert payload["job"] == preview["preview"]["job"]
        assert "selection" not in payload
    assert set(service.run_activity(run["id"], "retrieve_evidence")) == {"ok", "run_id", "status", "result_ref", "error_code"}


@pytest.mark.parametrize("change", ["job", "selected_fact", "unselected_fact"])
def test_changed_inputs_reject_stale_preview_and_preserve_previous_authorization(service, change):
    run = run_for(service)
    old = consent(service, run["id"])
    old_ref = service.run(run["id"])["consent"]["packet_ref"]
    if change == "job":
        changed = service.job(run["job_id"])
        changed["description"] += " React interfaces also required."
        service.import_job(changed)
    else:
        changed = service.profile("private")
        changed["evidence"][0 if change == "selected_fact" else -1]["claim"] += " Additional reviewed source fact."
        service.upsert_profile(changed)
    with pytest.raises(ValueError, match="stale"):
        service.grant_consent(run["id"], old["payload_hash"], old["profile_version"])
    assert service.run(run["id"])["consent"] is None
    fresh = consent(service, run["id"])
    assert fresh["payload_hash"] != old["payload_hash"]
    assert len(service.run(run["id"])["consent_history"]) == 2
    assert service.artifact(old_ref)["packet"] == old["preview"]
    assert service.llm.calls == []
    with service.store.connect() as db:
        assert service.store.get(db, "profile_revision", "private:1")["evidence"][0]["claim"] == profile()["evidence"][0]["claim"]


@pytest.mark.parametrize("change", ["job", "selected_fact"])
def test_concurrent_input_edit_and_consent_never_leave_stale_authorization(service, change):
    run = run_for(service)
    preview = service.consent_preview(run["id"])
    gate = threading.Barrier(2)
    def approve():
        gate.wait()
        try:
            service.grant_consent(run["id"], preview["payload_hash"], preview["profile_version"])
            return "approved_before_edit"
        except ValueError:
            return "stale_rejected"
    def edit():
        gate.wait()
        if change == "job":
            changed = service.job(run["job_id"])
            changed["description"] += " Additional public PostgreSQL qualification."
            service.import_job(changed)
        else:
            changed = service.profile("private")
            changed["evidence"][0]["claim"] += " Additional reviewed backend detail."
            service.upsert_profile(changed)
    with ThreadPoolExecutor(max_workers=2) as pool:
        approval, update = pool.submit(approve), pool.submit(edit)
        assert approval.result() in {"approved_before_edit", "stale_rejected"}
        update.result()
    assert service.run(run["id"])["consent"] is None
    assert not service.llm.calls


def test_graph_cannot_add_unapproved_facts_to_a_consent_packet(service):
    class CorruptMemory(GraphMemory):
        def evidence_for_job(self, candidate_id, job_id, limit=8):
            result = super().evidence_for_job(candidate_id, job_id, limit)
            result["evidence"][0]["claim"] += " Invented achievement."
            return result
    service.memory_factory = lambda path: CorruptMemory(path, "local")
    run = run_for(service)
    with pytest.raises(ActivityBlocked, match="GRAPH_EVIDENCE_MISMATCH"):
        service.consent_preview(run["id"])
    assert not service.llm.calls


def test_no_relevant_verified_evidence_blocks_without_paid_call(service):
    value = {**job(), "title": "Maritime Navigator", "description": "Ocean navigation.", "requirements": ["Navigation"]}
    run = run_for(service, value)
    preview = consent(service, run["id"])
    assert preview["preview"]["candidate"]["evidence"] == []
    for stage in STAGES[:3]:
        assert service.run_activity(run["id"], stage)["ok"]
    assert service.run_activity(run["id"], "analyze_fit")["error_code"] == "NO_RELEVANT_VERIFIED_EVIDENCE"
    assert not service.llm.calls


def test_legacy_run_packet_stage_hash_and_cached_results_remain_unchanged(service):
    run = run_for(service)
    with service.store.transaction() as db:
        saved = service.store.get(db, "run", run["id"])
        saved.pop("evidence_selection_version")
        saved.pop("consent_history")
        saved.pop("wait_seconds")
        service.store.put(db, "run", run["id"], saved)
    p, j = service.profile("private"), service.job(run["job_id"])
    expected = {"destination": "https://api.openai.com/v1", "profile_version": p["version"], "job_hash": j["content_hash"],
                "candidate": minimized_candidate(p), "job": service._model_job(j), "operations": ["fit_v2", "strategy", "materials", "outreach"]}
    assert service._packet(saved) == expected
    assert "years_experience_is_lower_bound" not in expected["candidate"]
    assert service._stage_hash(saved, "retrieve_evidence") == digest({"stage": "retrieve_evidence", "job": j["content_hash"], "profile": p["content_hash"]})
    consent(service, run["id"])
    finished = execute(service, run["id"])
    calls = len(service.llm.calls)
    assert "evidence_selection_version" not in service.create_run(j["id"], "private")
    assert "wait_seconds" not in service.create_run(j["id"], "private")
    execute(service, run["id"])
    assert len(service.llm.calls) == calls
    assert service.run(run["id"])["stages"] == finished["stages"]


def test_material_edit_keeps_previous_files_and_requires_new_approval(service):
    def renderer(p, j, materials, output):
        path = Path(output) / "tailored-resume.tex"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("\n".join(c["text"] for c in materials["resume_claims"]), encoding="utf-8")
        return {"tex_path": str(path), "pdf_status": "UNAVAILABLE"}
    service.resume_renderer = renderer
    run = run_for(service)
    consent(service, run["id"])
    run = execute(service, run["id"])
    previous = service.artifact(run["stages"]["tailor_resume"]["result_ref"])["data"]
    old_path = Path(previous["rendered"]["tex_path"])
    old_bytes = old_path.read_bytes()
    service.approve(run["id"], run["version"])
    edited = service.edit_materials(run["id"], {"resume_claims": list(reversed(previous["data"]["resume_claims"]))})
    current = service.artifact(edited["stages"]["tailor_resume"]["result_ref"])["data"]
    assert current["rendered"]["tex_path"] != str(old_path)
    assert old_path.read_bytes() == old_bytes
    assert edited["approved_version"] is None and edited["version"] > run["version"]
    assert service.artifact(run["stages"]["tailor_resume"]["result_ref"])["data"] == previous


@pytest.mark.parametrize("years", [None, "3+", 3])
def test_missing_or_lower_bound_experience_is_not_an_exact_seniority_ceiling(years):
    candidate = {"years_experience": years, "years_experience_is_lower_bound": True}
    assert V2Service._prefilter(candidate, {"title": "Staff Engineer"}) is None
    assert V2Service._prefilter({"years_experience": 3}, {"title": "Staff Engineer"})
