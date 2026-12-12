"""HTTP product flow with synthetic facts, local workflows and no network IO."""
from datetime import datetime, timezone
import json

from fastapi.testclient import TestClient
import pytest

from careerflow.api import create_app
from careerflow.config import Settings
from careerflow.fixtures import build_fixtures
from careerflow.llm import LLMService
from careerflow.llm_budget import BudgetLedger
from careerflow.resume import ResumeManager


HEADERS = {"X-CareerFlow": "1"}


class MockOpenAI:
    provider = "openai"
    model = "gpt-5.4-mini"

    def __init__(self, ledger):
        self.local = LLMService("offline", ledger=ledger)
        self.calls = []

    def structured(self, operation, payload, **kwargs):
        self.calls.append((operation, payload))
        return self.local.structured(operation, payload)

    def status(self):
        return {**self.local.status(), "provider": "mock-openai", "mode": "MOCK"}


@pytest.fixture
def http(tmp_path, monkeypatch):
    model = MockOpenAI(BudgetLedger(tmp_path/"mock-budget.sqlite3"))
    monkeypatch.setattr(LLMService, "from_env", classmethod(lambda cls, *args, **kwargs: model))
    # The actual private master template is never opened by this test suite.
    def render(self, profile, job, materials, output_dir):
        output_dir.mkdir(parents=True, exist_ok=True)
        path = output_dir/"tailored.tex"
        path.write_text("SYNTHETIC TEST ARTIFACT\n"+"\n".join(c["text"] for c in materials["resume_claims"]), encoding="utf8")
        return {"tex_path": str(path), "pdf_path": None, "pdf_status": "MOCK_NOT_COMPILED", "changes": ["Synthetic test output"]}
    monkeypatch.setattr(ResumeManager, "render", render)
    def ingest(self):
        profile = build_fixtures(datetime(2026, 12, 11, tzinfo=timezone.utc))["candidate"]
        return {**profile, "id": "private", "name": "PrivacyMarker", "email": "private-marker@example.test", "mode": "PRIVATE"}
    monkeypatch.setattr(ResumeManager, "ingest_private", ingest)
    with TestClient(create_app(Settings(tmp_path/"runtime", "local", "local", True, 20, 60))) as client:
        yield client, model


def start_fixture(client, profile_id="synthetic"):
    fixtures = client.post("/api/v2/demo/fixtures", headers=HEADERS).json()
    job_id = next(job["id"] for job in fixtures["jobs"] if job["company_id"] == "seedling")
    response = client.post("/api/v2/runs", headers=HEADERS, json={"job_id": job_id, "profile_id": profile_id})
    assert response.status_code == 200, response.text
    return response.json()["run"]


def event(client, run_id, name, payload=None):
    response = client.post(f"/api/v2/runs/{run_id}/events", headers=HEADERS, json={"name": name, "payload": payload or {}})
    assert response.status_code == 200, response.text
    return response.json()


def test_v2_dashboard_and_mutation_guards(http):
    client, model = http
    assert client.get("/v2").status_code == 200
    state = client.get("/api/v2/state").json()
    assert state["submission"] == "MANUAL" and state["workflow_mode"] == "local"
    assert state["profiles"][0]["kind"] == "synthetic"
    assert client.post("/api/v2/demo/fixtures").status_code == 403
    assert client.post("/api/v2/demo/fixtures", headers={**HEADERS, "Origin": "https://untrusted.example"}).status_code == 403
    assert not model.calls


def test_http_materials_referral_approval_manual_application_and_response(http):
    client, model = http
    run = start_fixture(client)
    identity = run["id"]
    detail = client.get(f"/api/v2/runs/{identity}").json()
    assert detail["artifacts"]["tailor_resume"]["data"]["data"]["screening_answers"]
    assert client.get(f"/api/v2/runs/{identity}/resume/tex").status_code == 200
    assert client.get(f"/api/v2/runs/{identity}/resume/pdf").status_code == 404
    event(client, identity, "referral_sent")
    event(client, identity, "referral_response", {"id": "test-referral", "mode": "FIXTURE"})
    current = client.get(f"/api/v2/runs/{identity}").json()["run"]
    event(client, identity, "approval", {"version": current["version"], "approved": True})
    assert client.get(f"/api/v2/runs/{identity}").json()["run"]["status"] != "APPLIED"
    event(client, identity, "manual_applied", {"version": current["version"], "confirmation": True})
    assert client.get(f"/api/v2/runs/{identity}").json()["run"]["status"] == "APPLIED"
    event(client, identity, "response", {"id": "test-interview", "type": "INTERVIEW", "mode": "FIXTURE"})
    updated = client.get(f"/api/v2/runs/{identity}").json()
    assert updated["run"]["status"] == "INTERVIEWING" and updated["run"]["followup_status"] == "CANCELLED"
    assert len(model.calls) == 4


def test_http_private_import_requires_exact_explicit_consent(http):
    client, model = http
    assert client.post("/api/v2/profiles/ingest", headers=HEADERS).status_code == 200
    assert not model.calls
    run = start_fixture(client, "private")
    identity = run["id"]
    assert run["error_code"] == "PRIVATE_CONSENT_REQUIRED" and not model.calls
    preview = client.get(f"/api/v2/runs/{identity}/consent").json()
    assert "PrivacyMarker" not in json.dumps(preview) and "private-marker@example.test" not in json.dumps(preview)
    assert client.post(f"/api/v2/runs/{identity}/consent", headers=HEADERS, json=preview).status_code == 422
    response = client.post(f"/api/v2/runs/{identity}/consent", headers=HEADERS, json={**preview, "authorize": True})
    assert response.status_code == 200, response.text
    detail = client.get(f"/api/v2/runs/{identity}").json()
    assert "tailor_resume" in detail["artifacts"]
    assert len(model.calls) == 4
    assert "PrivacyMarker" not in json.dumps(model.calls)
    assert "PrivacyMarker" not in json.dumps(detail["workflow"])


def test_http_material_edit_invalidates_version_without_sending_anything(http):
    client, _ = http
    run = start_fixture(client)
    identity = run["id"]
    detail = client.get(f"/api/v2/runs/{identity}").json()
    before = detail["run"]["version"]
    claims = detail["artifacts"]["tailor_resume"]["data"]["data"]["resume_claims"][:1]
    changed = client.put(f"/api/v2/runs/{identity}/materials", headers=HEADERS, json={"resume_claims": claims})
    assert changed.status_code == 200, changed.text
    assert changed.json()["version"] > before and changed.json()["approved_version"] is None
    bad = client.put(f"/api/v2/runs/{identity}/materials", headers=HEADERS,
                     json={"resume_claims": [{"evidence_id": "invented", "text": "Made up metric"}]})
    assert bad.status_code == 409


def test_http_unknown_policy_requires_explicit_bound_uncertainty_review(http):
    client, model = http
    fixture = build_fixtures(datetime.now(timezone.utc))["jobs"][5]
    fixture["requirements_classified"] = True
    job = client.app.state.v2.import_job(fixture)
    started = client.post("/api/v2/runs", headers=HEADERS, json={"job_id": job["id"]}).json()["run"]
    identity = started["id"]
    assert started["status"] == "NEEDS_REVIEW"
    preview = client.get(f"/api/v2/runs/{identity}/uncertainty").json()
    assert preview["can_acknowledge"] and preview["issues"] == ["UNKNOWN_POLICY"]
    declined = client.post(f"/api/v2/runs/{identity}/uncertainty", headers=HEADERS, json=preview)
    assert declined.status_code in {409, 422}
    before_calls = len(model.calls)
    acknowledged = client.post(f"/api/v2/runs/{identity}/uncertainty", headers=HEADERS, json={**preview, "accepted": True})
    assert acknowledged.status_code == 200, acknowledged.text
    current = client.get(f"/api/v2/runs/{identity}").json()["run"]
    assert current["version"] == preview["version"]
    assert len(model.calls) == before_calls
    assert client.app.state.v2.policy("unknown")["status"] == "UNKNOWN"
    event(client, identity, "approval", {"version": current["version"], "approved": True})
    event(client, identity, "manual_applied", {"version": current["version"], "confirmation": True})
    applied = client.get(f"/api/v2/runs/{identity}").json()["run"]
    assert applied["status"] == "APPLIED"


def test_http_mail_review_requires_explicit_matching_then_cancels_followup(http):
    client, _ = http
    run = start_fixture(client)
    response = client.post("/api/v2/mail/events", headers=HEADERS, json={"events": [{"id": "ambiguous-http", "mode": "FIXTURE", "type": "RECRUITER_RESPONSE", "company_id": "seedling"}]})
    assert response.status_code == 200, response.text
    state = client.get("/api/v2/state").json()
    assert len(state["mail_review"]) == 1
    resolved = client.post("/api/v2/mail/review/ambiguous-http", headers=HEADERS, json={"run_id": run["id"]})
    assert resolved.status_code == 200, resolved.text
    assert client.get("/api/v2/state").json()["mail_review"] == []
    assert client.get(f"/api/v2/runs/{run['id']}").json()["run"]["followup_status"] == "CANCELLED"


@pytest.mark.parametrize("storage_key", ["../private", "a"*31, "z"*32, "a"*32+"/.."])
def test_http_resume_download_rejects_malformed_version_storage_key(http, storage_key):
    client, _ = http
    run = start_fixture(client)
    service = client.app.state.v2
    ref = service.run(run["id"])["stages"]["tailor_resume"]["result_ref"]
    artifact = service.artifact(ref)
    assert client.get(f"/api/v2/runs/{run['id']}/resume/tex").status_code == 200
    artifact["data"]["rendered"]["storage_key"] = storage_key
    with service.store.transaction() as db:
        db.execute("UPDATE artifacts SET data=? WHERE ref=?", (json.dumps(artifact), ref))
    assert client.get(f"/api/v2/runs/{run['id']}/resume/tex").status_code == 404
