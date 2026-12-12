from copy import deepcopy
from datetime import datetime, timezone, timedelta
import json
from types import SimpleNamespace

import pytest

from careerflow.v3_discovery import V3DiscoveryService, deterministic_fit
from careerflow.v3_workflows import V3WorkflowEngine, discovery_plan


NOW = datetime(2026, 12, 11, 22, tzinfo=timezone.utc)
PROFILE = {"id": "private", "kind": "private", "name": "PRIVATE_IDENTIFIER", "email": "private@example.test",
           "years_experience": 3, "years_experience_is_lower_bound": True,
           "evidence": [{"id": "e-api", "verified": True, "claim": "Built Python APIs and SQL services.", "skills": ["Python", "APIs", "SQL"]},
                        {"id": "e-rag", "verified": True, "claim": "Built RAG and machine learning tools.", "skills": ["Python", "RAG", "Machine Learning"]},
                        {"id": "fake", "verified": False, "claim": "Expert Kubernetes", "skills": ["Kubernetes"]}]}


def job(identity="one", company="good", **fields):
    description = "Build production Python APIs and SQL services for customers. " * 7 + "\nRequirements\n3+ years of software engineering experience\nPython and SQL\nBenefits\nHealth insurance."
    return {"id": identity, "company_id": company, "company": company.title(), "title": "Backend Software Engineer",
            "location": "New York, NY", "application_url": f"https://jobs.ashbyhq.com/{company}/{identity}",
            "description": description, "requirements": ["Python", "SQL", "APIs"], "mode": "LIVE", "provider": "ashby",
            "source_url": f"https://api.ashbyhq.com/posting-api/job-board/{company}", "retrieved_at": NOW.isoformat(),
            "open_verified": True, "verification_status": "OPEN_VERIFIED", "provenance": [], **fields}


class Source:
    def __init__(self, records=None):
        self.records = records or {"good": [job()]}
        self.calls = []

    def watchlist(self, include_demo=False):
        return [{"id": name, "name": name.title(), "ats": "ashby", "board_id": name,
                 "careers_url": f"https://jobs.ashbyhq.com/{name}"} for name in self.records]

    def _ats_jobs(self, company, **kwargs):
        self.calls.append(company["id"])
        result = self.records[company["id"]]
        if isinstance(result, Exception):
            raise result
        return deepcopy(result)

    async def retrieve_job(self, value):
        raise AssertionError("Complete verified captures must not repeat retrieval")


class Domain:
    def __init__(self, tmp_path, source):
        self.data_dir, self.discovery = tmp_path, source
        self.records = {}
        self.profile_value = deepcopy(PROFILE)

    def profile(self, identity):
        assert identity == "private"
        return deepcopy(self.profile_value)

    def jobs(self):
        return list(self.records.values())

    def import_job(self, value):
        value = deepcopy(value)
        prior = next((j for j in self.records.values() if j["application_url"] == value["application_url"]), None)
        value["id"] = prior["id"] if prior else "stored-" + value["id"]
        self.records[value["id"]] = value
        return value


def setup(tmp_path, source=None):
    source = source or Source()
    domain = Domain(tmp_path, source)
    service = V3DiscoveryService(domain, clock=lambda: NOW)
    return service, V3WorkflowEngine(service, mode="local"), domain, source


def test_funnel_is_bounded_filters_hard_gaps_and_counts_duplicates(tmp_path):
    source = Source({"good": [job(), job(), job("staff", title="Staff Software Engineer"),
                               job("uk", location="London, United Kingdom"), job("closed", active=False)],
                     "bad": RuntimeError("secret provider response")})
    service, engine, _, _ = setup(tmp_path, source)
    batch = service.create_batch(["good", "bad"])
    engine.start(batch)
    detail = service.batch(batch["id"])
    assert detail["status"] == "PARTIAL"
    assert detail["counts"]["companies_succeeded"] == 1 and detail["counts"]["companies_failed"] == 1
    assert detail["counts"]["duplicates_removed"] == 1
    assert detail["counts"]["closed_removed"] == 1 and detail["counts"]["unsuitable_filtered"] == 2
    assert detail["counts"]["model_calls"] == 0
    assert [row["job_id"] for row in service.shortlist(batch["id"])] == ["stored-one"]
    assert "secret provider" not in json.dumps(detail)


def test_experience_is_a_user_stated_lower_bound_and_unknown_is_not_zero():
    result = deterministic_fit(job(), PROFILE, NOW)
    assert result["shortlist_candidate"] and result["experience_basis"] == "USER_STATED_MINIMUM"
    assert any("user-stated minimum" in text for text in result["reasons"])
    older = deterministic_fit(job(description=job()["description"].replace("3+ years", "5+ years")), PROFILE, NOW)
    assert not older["shortlist_candidate"] and older["seniority_fit"] == "REVIEW"
    assert any("does not establish" in text for text in older["gaps"])
    unknown = deterministic_fit(job(), {**PROFILE, "years_experience": None}, NOW)
    assert unknown["experience_gap"] is None and unknown["review_required"]


def test_specialist_title_clearance_and_unverified_evidence_do_not_inflate_fit():
    assert not deterministic_fit(job(title="Cyber Specialist, Software Deployment"), PROFILE, NOW)["shortlist_candidate"]
    value = deterministic_fit(job(description=job()["description"] + "\nCurrent active security clearance required."), PROFILE, NOW)
    assert value["review_required"] and not value["shortlist_candidate"]
    value = deterministic_fit(job(requirements=["Kubernetes"]), PROFILE, NOW)
    assert "fake" not in value["evidence_ids"] and not value["shortlist_candidate"]


def test_import_reuses_captured_full_jds_and_cross_batch_identity(tmp_path):
    service, engine, domain, source = setup(tmp_path)
    manifest = {"captured_at": NOW.isoformat(), "companies": [{"company_id": "good", "jobs": [job()]}],
                "source_manifest": {"observed": 100, "curated": 1},
                "research": {"provider": "nasiko", "excluded_hits": 3, "session_id": "public-session"}}
    first = service.import_verified_batch(manifest)
    engine.start(first)
    assert source.calls == []
    assert service.shortlist(first["id"])[0]["new_since_previous"]
    assert service.batch(first["id"])["source_manifest"] == manifest["source_manifest"]
    assert service.batch(first["id"])["research"] == manifest["research"]
    assert service.batch(first["id"])["counts"]["opportunities_discovered"] == 1
    assert service.batch(first["id"])["source_mode"] == "IMPORTED_PUBLIC_CAPTURE"
    second = service.import_verified_batch(manifest)
    engine.start(second)
    assert len(domain.jobs()) == 1
    assert service.shortlist(second["id"])[0]["new_since_previous"] is False
    assert source.calls == []


def test_completed_company_survives_new_service_without_network_repeat(tmp_path):
    service, _, domain, source = setup(tmp_path)
    batch = service.create_batch(["good"])
    planned = service.run_activity(batch["id"], "plan")
    original = service.run_activity(batch["id"], "company", planned["unit_ids"][0])
    restored = V3DiscoveryService(domain, clock=lambda: NOW)
    replay = restored.run_activity(batch["id"], "company", planned["unit_ids"][0])
    assert replay == original and source.calls == ["good"]
    assert restored.attempts(batch["id"])[-1]["artifact_reused"] == 1


def test_unknown_provider_outcome_is_not_repeated(tmp_path):
    service, engine, _, source = setup(tmp_path)
    batch = service.create_batch(["good"])
    unit = batch["company_unit_ids"][0]
    with service._db() as db:
        db.execute("INSERT INTO stages VALUES(?,?,?,?,?,?)", (batch["id"], "company", unit, "IN_FLIGHT", None, None))
    engine.start(batch)
    assert source.calls == []
    assert service.batch(batch["id"])["status"] == "PARTIAL"
    assert service.run_activity(batch["id"], "company", unit)["error_code"] == "RETRIEVAL_OUTCOME_UNRESOLVED"


def test_weak_search_hit_does_not_replace_existing_verified_employer_job(tmp_path):
    service, engine, domain, _ = setup(tmp_path)
    original = domain.import_job(job())
    weak = job(company="Unknown", verification_status="UNVERIFIED", open_verified=False, provider="nasiko", description="Short hit")
    weak["application_url"] = original["application_url"]
    batch = service.import_verified_batch({"captured_at": NOW.isoformat(), "companies": [{"company_id": "good", "jobs": [weak]}]})
    engine.start(batch)
    assert domain.jobs()[0]["description"] == original["description"]
    assert domain.jobs()[0]["company"] == "Good"
    assert service.shortlist(batch["id"]) == []


def test_old_or_incomplete_capture_stays_unverified_and_bad_import_is_atomic(tmp_path):
    service, engine, _, _ = setup(tmp_path)
    with pytest.raises(ValueError):
        service.import_verified_batch({"captured_at": (NOW-timedelta(days=3)).isoformat(), "companies": [{"company_id": "good", "jobs": []}]})
    assert service.batches() == []
    for value in (job(description="Snippet"), job(retrieved_at=(NOW-timedelta(days=3)).isoformat())):
        batch = service.import_verified_batch({"captured_at": NOW.isoformat(), "companies": [{"company_id": "good", "jobs": [value]}]})
        engine.start(batch)
        assert not service.shortlist(batch["id"])


def test_native_definition_has_independent_units_and_no_private_cloud_payload(tmp_path):
    service, _, _, _ = setup(tmp_path)
    host = SimpleNamespace(started=False, mode="diagrid", registration_callback=None)
    engine = V3WorkflowEngine(service, host)
    activities, workflows = {}, {}
    runtime = SimpleNamespace(register_activity=lambda fn, name: activities.update({name: fn}),
                              register_workflow=lambda fn, name: workflows.update({name: fn}))
    host.registration_callback(runtime, object())
    assert set(workflows) == {"careerflow.discovery.v3"}
    assert len(activities) == 4
    batch = service.create_batch(["good"])
    class Context:
        def __init__(self): self.inputs = []; self.statuses = []
        def set_custom_status(self, value): self.statuses.append(value)
        def call_activity(self, name, input):
            self.inputs.append(input)
            return activities[name](None, input)
    ctx = Context(); generator = engine.workflow(ctx, {"batch_id": batch["id"]}); result = None
    while True:
        try: result = generator.send(result)
        except StopIteration as done:
            assert done.value["status"] == "COMPLETE"
            break
        assert set(result) == {"ok", "batch_id", "unit_id", "status", "result_ref", "error_code", "unit_ids", "counts"}
        assert "PRIVATE_IDENTIFIER" not in json.dumps(result) and "private@example.test" not in json.dumps(result)
    assert all(set(v) == {"batch_id", "unit_id"} for v in ctx.inputs)
    assert len(ctx.inputs) == 4
