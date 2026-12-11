"""Offline workflow behavior. These tests do not claim live Diagrid verification."""
from datetime import datetime, timedelta, timezone
import json
import sqlite3

import pytest

from careerflow.core import Service
from careerflow.workflows import WorkflowEngine


@pytest.fixture
def product(tmp_path):
    service = Service(tmp_path)
    service.seed()
    service.discover_fixture()
    engine = WorkflowEngine(service, mode="local", referral_seconds=20,
                            followup_seconds=60, demo=True, data_dir=tmp_path)
    engine.start_worker()
    return service, engine


def start(service, engine, job="seedling-api"):
    app = service.create_application(job)
    engine.start(app)
    return service.get_application(app["id"])


def test_referral_clock_starts_only_after_marked_sent(product):
    service, engine = product
    app = start(service, engine, "relay-backend")
    assert engine.status(app["id"])["phase"] == "REFERRAL_SEND"
    engine.tick(datetime.now(timezone.utc) + timedelta(days=100))
    assert service.get_application(app["id"])["state"] != "APPLIED"
    assert engine.status(app["id"])["deadline"] is None


def test_referral_timer_persists_across_new_engine_and_service(product, tmp_path):
    service, engine = product
    app = start(service, engine, "relay-backend")
    engine.event(app["id"], "referral_sent", {"event_id": "sent-1"})
    waiting = engine.status(app["id"])
    assert waiting["phase"] == "REFERRAL_WAIT"
    engine.stop_worker()
    restarted = Service(tmp_path)
    recovery = WorkflowEngine(restarted, mode="local", referral_seconds=20,
                              followup_seconds=60, demo=True, data_dir=tmp_path)
    recovery.tick(datetime.fromisoformat(waiting["deadline"]) + timedelta(seconds=1))
    recovered = restarted.get_application(app["id"])
    assert recovered["workflow_id"] == app["workflow_id"]
    assert recovered["referral_status"] == "TIMED_OUT"
    assert recovered["state"] == "AWAITING_APPROVAL"


def test_referral_response_before_timer(product):
    service, engine = product
    app = start(service, engine, "relay-backend")
    engine.event(app["id"], "referral_sent", {})
    engine.event(app["id"], "referral", {"event_id": "referral-1", "message": "Synthetic referral confirmed"})
    current = service.get_application(app["id"])
    assert current["referral_status"] == "RECEIVED"
    assert current["state"] == "AWAITING_APPROVAL"


def test_stale_approval_is_rejected_then_current_approval_submits(product):
    service, engine = product
    app = start(service, engine)
    engine.event(app["id"], "approval", {"version": app["version"] - 1, "approved": True})
    assert service.get_application(app["id"])["state"] != "APPLIED"
    engine.event(app["id"], "approval", {"version": app["version"], "approved": True})
    applied = service.get_application(app["id"])
    assert applied["state"] == "APPLIED"
    assert applied["receipt"]


def test_rejection_closes_without_submission(product):
    service, engine = product
    app = start(service, engine)
    engine.event(app["id"], "approval", {"version": app["version"], "approved": False})
    closed = service.get_application(app["id"])
    assert closed["state"] == "CLOSED"
    assert not closed.get("receipt")


def test_response_cancels_followup_and_updates_tracker(product):
    service, engine = product
    app = start(service, engine)
    engine.event(app["id"], "approval", {"version": app["version"], "approved": True})
    engine.event(app["id"], "response", {"id": "recruiter-1", "type": "interview", "message": "Demo interview invitation", "source": "SANDBOX"})
    engine.tick(datetime.now(timezone.utc) + timedelta(days=20))
    updated = service.get_application(app["id"])
    assert updated["state"] == "INTERVIEWING"
    assert updated["followup_status"] == "CANCELLED"
    assert not any(row["event"] == "activity_started" and row["details"].get("activity") == "follow_up"
                   for row in service.timeline(app["id"]))


def test_due_followup_is_a_draft_not_a_message_send(product):
    service, engine = product
    app = start(service, engine)
    engine.event(app["id"], "approval", {"version": app["version"], "approved": True})
    deadline = engine.status(app["id"])["deadline"]
    engine.tick(datetime.fromisoformat(deadline) + timedelta(seconds=1))
    current = service.get_application(app["id"])
    assert current["state"] == "APPLIED"
    assert current["followup_status"] == "DUE"


def test_event_id_dedup_and_workflow_start_idempotency(product):
    service, engine = product
    app = start(service, engine, "relay-backend")
    assert engine.start(app) == app["workflow_id"]
    payload = {"event_id": "same-confirmation"}
    engine.event(app["id"], "referral_sent", payload)
    engine.event(app["id"], "referral_sent", payload)
    with sqlite3.connect(engine.path) as db:
        count = db.execute("SELECT COUNT(*) FROM events WHERE app_id=?", (app["id"],)).fetchone()[0]
    assert count == 1
    assert len([x for x in service.timeline(app["id"]) if x["event"] == "workflow_scheduled"]) == 1


def test_accelerated_timer_requires_explicit_demo(product):
    service, _ = product
    with pytest.raises(ValueError, match="Accelerated"):
        WorkflowEngine(service, mode="local", referral_seconds=20)


def test_missing_diagrid_credentials_never_selects_local(product, monkeypatch):
    service, _ = product
    for key in ("DAPR_API_TOKEN", "DAPR_HTTP_ENDPOINT", "DAPR_GRPC_ENDPOINT"):
        monkeypatch.delenv(key, raising=False)
    engine = WorkflowEngine(service, mode="diagrid")
    with pytest.raises(RuntimeError, match="DIAGRID mode requires"):
        engine.start_worker()
    assert engine.mode == "diagrid"


def test_response_intake_wins_even_if_timer_already_selected(product):
    service, engine = product
    app = start(service, engine)
    engine.event(app["id"], "approval", {"version": app["version"], "approved": True})
    # Model the cloud race: the timer was selected, so the response event will
    # never be consumed by the workflow. Input ingestion must still persist it.
    engine.mode = "diagrid"
    engine.event(app["id"], "response", {"id": "race-reply", "type": "interview", "source": "SANDBOX"})
    service.follow_up(app["id"])
    engine._activity("waiting", app["id"], {"state": "APPLIED", "followup_status": "PENDING"})
    current = service.get_application(app["id"])
    assert current["state"] == "INTERVIEWING"
    assert current["followup_status"] == "CANCELLED"


def test_recruiter_reply_after_workflow_completion_is_not_lost(product):
    service, engine = product
    app = start(service, engine)
    engine.event(app["id"], "approval", {"version": app["version"], "approved": True})
    deadline = engine.status(app["id"])["deadline"]
    engine.tick(datetime.fromisoformat(deadline) + timedelta(seconds=1))
    assert engine.status(app["id"])["phase"] == "COMPLETE"
    engine.event(app["id"], "response", {"id": "late-reply", "type": "offer", "source": "MANUAL"})
    assert service.get_application(app["id"])["state"] == "OFFER"


def test_explicit_reconsideration_uses_new_workflow_and_clears_old_events(product):
    service, engine = product
    app = start(service, engine, "unknown-role")
    assert app["state"] == "NEEDS_REVIEW"
    assert engine.status(app["id"])["phase"] == "COMPLETE"
    engine.event(app["id"], "approval", {"version": app["version"], "approved": True, "event_id": "old-buffered"})
    policy = dict(service.detail("seedling-api")["policy"])
    service.save_policy("unknown", policy)
    reconsidered = engine.reconsider(app["id"])
    assert reconsidered["id"] == app["id"]
    assert reconsidered["workflow_id"] != app["workflow_id"]
    assert reconsidered["state"] == "AWAITING_APPROVAL"
    assert not reconsidered.get("approved_version")
    assert app["workflow_id"] in reconsidered["previous_workflow_ids"]
    assert not reconsidered.get("receipt")
    attempts = [row["details"]["attempt"] for row in service.timeline(app["id"])
                if row["event"] == "activity_started" and row["details"].get("activity") == "evaluate"]
    assert attempts == [1, 1], "An intentional new decision is not an activity retry"


def test_reconsideration_cannot_replace_a_waiting_workflow(product):
    service, engine = product
    app = start(service, engine)
    with pytest.raises(ValueError, match="held or needs-review"):
        engine.reconsider(app["id"])
