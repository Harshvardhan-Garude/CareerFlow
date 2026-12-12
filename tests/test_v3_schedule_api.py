"""Isolated local app wiring; no live server, account, provider or timer runs."""
from copy import deepcopy
from types import SimpleNamespace

from fastapi.testclient import TestClient
import pytest

from careerflow.api import create_app
from careerflow.config import Settings
from careerflow.llm import LLMService
from careerflow.llm_budget import BudgetLedger


HEADERS = {"X-CareerFlow": "1"}


@pytest.fixture
def api(tmp_path, monkeypatch):
    from careerflow.v2_discovery import V2Discovery
    from careerflow.gmail_readonly import GmailReadOnly
    from careerflow.retrieval import RetrievalClient
    from careerflow.nasiko_research import NasikoResearchClient

    model = LLMService("offline", ledger=BudgetLedger(tmp_path / "budget.sqlite3"))
    monkeypatch.setattr(LLMService, "from_env", classmethod(lambda cls: model))
    outbound = []
    def forbidden(*args, **kwargs):
        outbound.append(True)
        raise AssertionError("Provider work is forbidden in schedule endpoint tests")
    for owner, names in ((V2Discovery, ("_ats_jobs", "discover_company", "retrieve_job")),
                         (GmailReadOnly, ("search_messages", "get_message")),
                         (RetrievalClient, ("search", "scrape")),
                         (NasikoResearchClient, ("research",)),
                         (LLMService, ("structured",))):
        for name in names:
            if hasattr(owner, name):
                monkeypatch.setattr(owner, name, forbidden)
    app = create_app(Settings(tmp_path / "data", "local", "local", True, 20, 60))
    with TestClient(app) as client:
        app.state.v2.upsert_profile({"id": "private", "kind": "private", "name": "Isolated test profile",
                                     "evidence": [], "history_complete": False}, kind="private")
        yield SimpleNamespace(client=client, app=app, state=app.state, outbound=outbound)
    assert outbound == []


def config(api):
    response = api.client.get("/api/v3/schedule")
    assert response.status_code == 200, response.text
    return response.json()


def configure(api, **changes):
    response = api.client.put("/api/v3/schedule", headers=HEADERS,
                              json={"company_ids": ["airbnb"], **changes})
    assert response.status_code == 200, response.text
    return response.json()


def approve(api, digest, **changes):
    return api.client.post("/api/v3/schedule/budget-approval", headers=HEADERS,
                           json={"config_digest": digest, "confirmed": True, **changes})


def enable(api, digest, **changes):
    return api.client.post("/api/v3/schedule/enabled", headers=HEADERS,
                           json={"enabled": True, "config_digest": digest, "confirmed": True, **changes})


def assert_no_schedule(api):
    assert config(api)["active_schedule_id"] is None
    assert api.state.v3_schedule.cycles() == []
    assert api.state.v3_discovery.batches() == []
    assert api.state.v3_mail.batches() == []
    assert not api.outbound


def test_actual_local_app_construction_and_reads_are_disabled_and_idle(api):
    value = config(api)
    assert not value["schedule_enabled"] and not value["budget_approved"]
    assert value["config"]["local_time"] == "10:00"
    assert value["config"]["provider_credit_caps"] == {"direct_firecrawl": 0, "nasiko_gateway": 0, "models": 0}
    assert value["execution_verification"] == "LOCAL_TESTED_NOT_LIVE_VERIFIED"
    response = api.client.get("/api/v3/dashboard?mode=private")
    assert response.status_code == 200
    dashboard = response.json()
    assert dashboard["schedule"]["schedule_enabled"] is False
    assert "source_coverage" in dashboard
    assert_no_schedule(api)


def test_shared_worker_registration_contains_isolated_versions_once(api):
    activities, workflows = [], []
    runtime = SimpleNamespace(register_activity=lambda fn, name: activities.append(name),
                              register_workflow=lambda fn, name: workflows.append(name))
    api.state.engine.registration_callback(runtime, object())
    assert {"careerflow.discovery.v3", "careerflow.mailbox.v3", "careerflow.daily.v3"} <= set(workflows)
    assert len(activities) == len(set(activities)) and len(workflows) == len(set(workflows))
    assert any(name.endswith(".v2") for name in workflows)
    assert_no_schedule(api)


def test_configuration_and_budget_approval_alone_never_activate(api):
    cfg = configure(api, local_time="11:15", alert_limit=2, response_limit=1)
    assert not cfg["schedule_enabled"] and not cfg["budget_approved"]
    assert approve(api, cfg["config_digest"]).status_code == 200
    assert config(api)["budget_approved"] and not config(api)["schedule_enabled"]
    assert_no_schedule(api)
    changed = configure(api, local_time="11:20")
    assert not changed["budget_approved"]
    assert enable(api, cfg["config_digest"]).status_code == 409
    assert_no_schedule(api)


@pytest.mark.parametrize("confirmation", [None, False, 0, 1, "true"])
def test_http_approval_requires_literal_confirmation(api, confirmation):
    cfg = configure(api)
    assert approve(api, cfg["config_digest"], confirmed=confirmation).status_code == 409
    assert not config(api)["budget_approved"]
    assert enable(api, cfg["config_digest"], confirmed=True).status_code == 409
    assert_no_schedule(api)


@pytest.mark.parametrize("confirmation", [None, False, 1, "true"])
def test_http_enable_requires_separate_literal_confirmation(api, confirmation):
    cfg = configure(api)
    assert approve(api, cfg["config_digest"]).status_code == 200
    assert enable(api, cfg["config_digest"], confirmed=confirmation).status_code == 409
    assert not config(api)["schedule_enabled"]
    assert_no_schedule(api)


def test_explicit_local_activation_only_persists_a_future_wait_and_disable_stops_it(api):
    cfg = configure(api)
    assert approve(api, cfg["config_digest"]).status_code == 200
    response = enable(api, cfg["config_digest"])
    assert response.status_code == 200, response.text
    assert response.json()["workflow_id"].startswith("cf-v3-daily-")
    current = config(api)
    assert current["schedule_enabled"] and current["persisted_next_tick_utc"]
    assert len(api.state.v3_schedule.cycles()) == 1
    assert api.state.v3_schedule.cycles()[0]["status"] == "WAITING"
    assert not api.state.v3_discovery.batches() and not api.state.v3_mail.batches()
    disabled = api.client.post("/api/v3/schedule/enabled", headers=HEADERS, json={"enabled": False})
    assert disabled.status_code == 200 and not disabled.json()["schedule_enabled"]
    assert api.state.v3_schedule_engine.tick() is None


@pytest.mark.parametrize("mode,cap", [("DIRECT_FIRECRAWL", "direct_firecrawl"), ("NASIKO_GATEWAY", "nasiko_gateway")])
def test_paid_provider_config_cannot_activate_even_with_budget_approval(api, mode, cap):
    caps = {"direct_firecrawl": 0, "nasiko_gateway": 0, "models": 0}
    caps[cap] = 3
    cfg = configure(api, provider_mode=mode, provider_credit_caps=caps)
    assert approve(api, cfg["config_digest"]).status_code == 200
    rejected = enable(api, cfg["config_digest"])
    assert rejected.status_code == 409
    assert "ENFORCEMENT_UNAVAILABLE" in rejected.json()["detail"]
    assert not config(api)["schedule_enabled"]
    assert_no_schedule(api)


def test_caps_models_and_unknown_flags_fail_without_config_mutation(api):
    initial = config(api)
    for changes in ({"alert_limit": 11}, {"response_limit": 6}, {"lookback_days": 8}, {"max_companies": 13},
                    {"per_company_limit": 31}, {"shortlist_limit": 11}, {"schedule_enabled": True},
                    {"provider_credit_caps": {"direct_firecrawl": 0, "nasiko_gateway": 0, "models": 1}}):
        rejected = api.client.put("/api/v3/schedule", headers=HEADERS, json=changes)
        assert rejected.status_code == 409
        assert config(api)["config_digest"] == initial["config_digest"]
    assert_no_schedule(api)


def test_source_configuration_edit_invalidates_approval_before_any_start(api, monkeypatch):
    cfg = configure(api)
    assert approve(api, cfg["config_digest"]).status_code == 200
    sources = deepcopy(api.state.v3_sources.watchlist(True))
    next(company for company in sources if company["id"] == "airbnb")["board_id"] = "changed-board"
    monkeypatch.setattr(api.state.v3_sources, "watchlist", lambda *args: deepcopy(sources))
    assert not config(api)["budget_approved"]
    assert enable(api, cfg["config_digest"]).status_code == 409
    assert_no_schedule(api)


def test_unverified_non_ats_company_cannot_enter_zero_credit_schedule(api):
    source = next(company for company in api.state.v3_sources.watchlist(True) if not company.get("ats"))
    cfg = configure(api, company_ids=[source["id"]])
    assert approve(api, cfg["config_digest"]).status_code == 200
    response = enable(api, cfg["config_digest"])
    assert response.status_code == 409 and "REQUIRES_OFFICIAL_ATS" in response.json()["detail"]
    assert_no_schedule(api)


def test_schedule_writes_obey_existing_local_csrf_and_origin_guards(api):
    for path in ("/api/v3/schedule/budget-approval", "/api/v3/schedule/enabled"):
        assert api.client.post(path, json={"confirmed": True, "enabled": True}).status_code == 403
        assert api.client.post(path, headers={**HEADERS, "Origin": "https://untrusted.example"}, json={}).status_code == 403
    assert api.client.put("/api/v3/schedule", json={"local_time": "12:00"}).status_code == 403
    assert_no_schedule(api)


def test_scheduling_failure_clears_enabled_flag_and_hides_provider_error(api, monkeypatch):
    cfg = configure(api)
    assert approve(api, cfg["config_digest"]).status_code == 200
    def failed_start():
        raise RuntimeError("PRIVATE_PROVIDER_CREDENTIAL_MARKER")
    monkeypatch.setattr(api.state.v3_schedule_engine, "start", failed_start)
    response = enable(api, cfg["config_digest"])
    assert response.status_code in {409, 503}
    assert "PRIVATE_PROVIDER_CREDENTIAL_MARKER" not in response.text
    assert not config(api)["schedule_enabled"]
    assert_no_schedule(api)
