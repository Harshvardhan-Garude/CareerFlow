"""Before-run approval and demonstration privacy, using synthetic data only.

The router runs with an isolated V2 store and a recording model that delegates
to the deterministic offline implementation. No live worker or provider exists.
"""
import copy
from datetime import datetime, timezone
import json
import threading
from types import SimpleNamespace

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient
import pytest

from careerflow.llm import LLMService
from careerflow.llm_budget import BudgetLedger
from careerflow.memory import GraphMemory
from careerflow.storage import digest
from careerflow.v2 import ActivityBlocked, STAGES, V2Service
from careerflow.v3_api import router


NOW = datetime(2026, 12, 11, tzinfo=timezone.utc)
HEADERS = {"X-CareerFlow": "1"}


class RecordingModel:
    provider = "openai"
    model = "gpt-5.4-mini"

    def __init__(self, path):
        self.offline = LLMService("offline", ledger=BudgetLedger(path))
        self.calls = []

    def structured(self, operation, payload, **kwargs):
        self.calls.append((operation, copy.deepcopy(payload)))
        return self.offline.structured(operation, payload)


class NoProvider:
    def __init__(self):
        self.calls = []

    def watchlist(self):
        return []

    def batches(self):
        return []

    def __getattr__(self, name):
        def forbidden(*args, **kwargs):
            self.calls.append(name)
            raise AssertionError("A consent preview must not call any provider")
        return forbidden


class PreparationEngine:
    """Execute the actual domain stages after recording that consent is present."""
    def __init__(self, service):
        self.service = service
        self.starts = []

    def start(self, run):
        assert run["consent"] is not None
        preview = self.service.consent_preview(run["id"])
        assert run["consent"]["payload_hash"] == preview["payload_hash"]
        self.starts.append(copy.deepcopy(run))
        for stage in STAGES:
            result = self.service.run_activity(run["id"], stage)
            assert result["ok"], (stage, result)
        return run["workflow_id"]


@pytest.fixture
def api(tmp_path):
    model = RecordingModel(tmp_path / "mock-budget.sqlite3")
    provider = NoProvider()
    svc = V2Service(tmp_path / "v2", llm=model, discovery=provider,
                    memory_factory=lambda path: GraphMemory(path, "local"), clock=lambda: NOW)
    svc.upsert_profile({"id": "private", "name": "PRIVATE-NAME-MARKER", "email": "private-marker@example.test",
                        "mode": "PRIVATE", "years_experience": 3, "years_experience_is_lower_bound": True,
                        "experience_source": "USER_STATED", "skills": ["Python", "Baking"], "history_complete": True,
                        "master_resume": "PRIVATE-RAW-RESUME-MARKER", "evidence": [
                            {"id": "backend", "claim": "Built Python APIs with automated tests.", "skills": ["Python", "REST APIs", "Testing"], "verified": True, "source_span": [1, 20]},
                            {"id": "unrelated", "claim": "PRIVATE-UNRELATED-FACT-MARKER: baked pastries.", "skills": ["Baking"], "verified": True}],
                        "contacts": [{"id": "private-contact", "company_id": "elsewhere", "name": "PRIVATE-CONTACT-MARKER", "verified": True}]})
    job = svc.import_job({"company_id": "example", "company": "Example Public Employer", "title": "Backend Engineer",
                          "requisition_id": "PUBLIC-REQ", "location": "United States", "mode": "FIXTURE", "active": True,
                          "description": "Build Python APIs. Required qualifications: Python and automated testing.",
                          "requirements": ["Python", "Testing"], "requirements_classified": True,
                          "verification_status": "FIXTURE", "application_url": "https://example.test/jobs/public-req"})
    engine = PreparationEngine(svc)
    app = FastAPI()
    app.state.v2, app.state.v2_engine, app.state.v3_discovery = svc, engine, provider
    app.include_router(router)

    @app.exception_handler(ValueError)
    def invalid(request: Request, exc):
        return JSONResponse({"detail": str(exc)}, status_code=409)

    @app.exception_handler(KeyError)
    def missing(request: Request, exc):
        return JSONResponse({"detail": "Not found"}, status_code=404)

    @app.exception_handler(ActivityBlocked)
    def blocked(request: Request, exc):
        return JSONResponse({"detail": exc.code}, status_code=409)

    with TestClient(app) as client:
        yield SimpleNamespace(client=client, service=svc, model=model, provider=provider, engine=engine, job=job)
    svc.close()


def preview(api):
    response = api.client.get(f"/api/v3/opportunities/{api.job['id']}/consent")
    assert response.status_code == 200, response.text
    return response.json()


def post(api, packet, **changes):
    body = {"authorize": True, "payload_hash": packet["payload_hash"], "profile_version": packet["profile_version"], **changes}
    return api.client.post(f"/api/v3/opportunities/{api.job['id']}/prepare", json=body, headers=HEADERS)


def database_snapshot(api):
    with api.service.store.connect() as db:
        return {table: [tuple(row) for row in db.execute(f"SELECT * FROM {table} ORDER BY 1")]
                for table in ("records", "run_keys", "artifacts", "audit")}


def test_read_only_preview_creates_no_run_artifact_consent_or_provider_call(api):
    before = database_snapshot(api)
    first, second = preview(api), preview(api)
    assert first == second
    assert first["workflow_started"] is False and first["model_calls"] == 0
    assert first["selection"]["selected_ids"] == ["backend"]
    assert first["preview"]["destination"] == "https://api.openai.com/v1"
    assert first["preview"]["candidate"]["years_experience_is_lower_bound"] is True
    assert digest(first["preview"]) == first["payload_hash"]
    serialized = json.dumps(first)
    assert all(secret not in serialized for secret in ("PRIVATE-NAME-MARKER", "private-marker@example.test", "PRIVATE-RAW-RESUME-MARKER", "PRIVATE-UNRELATED-FACT-MARKER", "PRIVATE-CONTACT-MARKER", "source_span"))
    assert database_snapshot(api) == before
    assert not api.service.runs() and not api.model.calls and not api.provider.calls and not api.engine.starts


@pytest.mark.parametrize("authorize", [None, False, 0, 1, "true", "false"])
def test_explicit_boolean_authorization_is_required_before_creating_any_run(api, authorize):
    packet = preview(api)
    before = database_snapshot(api)
    response = post(api, packet, authorize=authorize)
    assert response.status_code == 422
    assert database_snapshot(api) == before
    assert not api.engine.starts and not api.model.calls


def test_missing_authorization_is_rejected_before_any_run(api):
    packet = preview(api)
    response = api.client.post(f"/api/v3/opportunities/{api.job['id']}/prepare", headers=HEADERS,
                               json={"payload_hash": packet["payload_hash"], "profile_version": packet["profile_version"]})
    assert response.status_code == 422
    assert not api.service.runs() and not api.model.calls


@pytest.mark.parametrize("field,value", [("profile_version", True), ("profile_version", "1"), ("profile_version", 1.0),
                                        ("payload_hash", "not-a-hash"), ("payload_hash", None)])
def test_invalid_packet_binding_types_cannot_start_preparation(api, field, value):
    packet = preview(api)
    before = database_snapshot(api)
    response = post(api, packet, **{field: value})
    assert response.status_code in {409, 422}
    assert database_snapshot(api) == before
    assert not api.model.calls and not api.engine.starts


@pytest.mark.parametrize("change", ["job", "selected_fact", "unselected_fact"])
def test_stale_private_preview_is_rejected_without_creating_a_run(api, change):
    packet = preview(api)
    if change == "job":
        value = api.service.job(api.job["id"])
        value["description"] += " PostgreSQL is also required."
        api.service.import_job(value)
    else:
        value = api.service.profile("private")
        value["evidence"][0 if change == "selected_fact" else 1]["claim"] += " New reviewed detail."
        api.service.upsert_profile(value)
    before = database_snapshot(api)
    response = post(api, packet)
    assert response.status_code == 409
    assert database_snapshot(api) == before
    assert not api.service.runs() and not api.model.calls and not api.engine.starts


def test_authorized_prepare_binds_the_actual_payload_and_reuses_one_run(api):
    packet = preview(api)
    response = post(api, packet, preview={"candidate": {"name": "CLIENT-INVENTED", "evidence": []}},
                    destination="https://unapproved.example.test", profile_id="synthetic")
    assert response.status_code == 200, response.text
    run = response.json()["run"]
    assert run["profile_id"] == "private"
    assert run["consent"]["payload_hash"] == packet["payload_hash"]
    assert run["consent"]["destination"] == "openai"
    assert api.service.artifact(run["consent"]["packet_ref"])["packet"] == packet["preview"]
    assert len(api.model.calls) == 4
    for operation, payload in api.model.calls:
        assert payload["candidate"] == packet["preview"]["candidate"]
        assert payload["job"] == packet["preview"]["job"]
        assert "CLIENT-INVENTED" not in json.dumps(payload)
    repeated = post(api, packet)
    assert repeated.status_code == 200 and repeated.json()["run"]["id"] == run["id"]
    assert len(api.service.runs()) == 1 and len(api.model.calls) == 4
    assert len(api.service.run(run["id"])["consent_history"]) == 1


def test_existing_legacy_run_is_not_replaced_or_authorized_by_a_new_packet(api):
    run = api.service.create_run(api.job["id"], "private")
    with api.service.store.transaction() as db:
        legacy = api.service.store.get(db, "run", run["id"])
        legacy.pop("evidence_selection_version")
        api.service.store.put(db, "run", run["id"], legacy)
    packet = preview(api)
    before = database_snapshot(api)
    response = post(api, packet)
    assert response.status_code == 409
    assert database_snapshot(api) == before
    assert api.service.runs() == [legacy]
    assert not api.engine.starts and not api.model.calls


def test_a_packet_for_one_opportunity_cannot_authorize_another(api):
    packet = preview(api)
    other = api.service.import_job({**api.job, "id": "new-job", "requisition_id": "OTHER-REQ",
                                   "application_url": "https://example.test/jobs/other", "canonical_url": "https://example.test/jobs/other"})
    assert other["id"] != api.job["id"]
    before = database_snapshot(api)
    response = api.client.post(f"/api/v3/opportunities/{other['id']}/prepare", headers=HEADERS,
                               json={"authorize": True, "payload_hash": packet["payload_hash"], "profile_version": packet["profile_version"]})
    assert response.status_code == 409
    assert database_snapshot(api) == before
    assert not api.service.runs() and not api.model.calls and not api.engine.starts


def test_prepare_releases_service_lock_before_entering_workflow_engine(api, monkeypatch):
    packet = preview(api)
    start = api.engine.start
    def start_with_background_activity(run):
        completed, errors = threading.Event(), []
        def read_consent():
            try:
                assert api.service.consent_preview(run["id"])["payload_hash"] == packet["payload_hash"]
            except BaseException as exc:
                errors.append(exc)
            finally:
                completed.set()
        worker = threading.Thread(target=read_consent, daemon=True)
        worker.start()
        # A local engine can hold its own lock while a background activity needs
        # the service lock. The HTTP handoff must not hold the reverse order.
        assert completed.wait(2), "Preparation retained the service lock while entering the workflow engine"
        worker.join(2)
        assert not errors
        return start(run)
    monkeypatch.setattr(api.engine, "start", start_with_background_activity)
    response = post(api, packet)
    assert response.status_code == 200
    assert len(api.model.calls) == 4


def test_demo_endpoints_cannot_return_private_profiles_runs_mail_or_mutable_jobs(api, monkeypatch):
    synthetic = api.service.create_run(api.job["id"], "synthetic")
    # Only the recorded public retrieval artifact is used by the demo projection.
    assert api.service.run_activity(synthetic["id"], "retrieve_jd")["ok"]
    private = api.service.create_run(api.job["id"], "private")
    mutated = api.service.job(api.job["id"])
    mutated.update(company="PRIVATE-MAIL-COMPANY-MARKER", title="PRIVATE-MAIL-TITLE-MARKER",
                   location="PRIVATE-ADDRESS-MARKER")
    api.service.import_job(mutated)
    original_profile = api.service.profile
    def only_synthetic(identity="synthetic"):
        assert identity == "synthetic", "Demo read the private profile"
        return original_profile(identity)
    monkeypatch.setattr(api.service, "profile", only_synthetic)
    monkeypatch.setattr(api.service, "job", lambda *_: pytest.fail("Demo read mutable job metadata"))
    monkeypatch.setattr(api.service, "mail_review", lambda: pytest.fail("Demo read private mail review"))
    monkeypatch.setattr(api.service, "run_detail", lambda *_: pytest.fail("Demo read raw private-capable detail"))
    monkeypatch.setattr(api.provider, "batches", lambda: pytest.fail("Demo read private discovery results"))
    dashboard = api.client.get("/api/v3/dashboard?mode=demo")
    detail = api.client.get(f"/api/v3/demo/runs/{synthetic['id']}")
    denied = api.client.get(f"/api/v3/demo/runs/{private['id']}")
    assert dashboard.status_code == detail.status_code == 200 and denied.status_code == 404
    for response in (dashboard, detail, denied):
        assert "PRIVATE-" not in response.text and "private-marker@example.test" not in response.text
    assert dashboard.json()["mail_review"] == []
    assert not api.model.calls and not api.provider.calls and not api.engine.starts
