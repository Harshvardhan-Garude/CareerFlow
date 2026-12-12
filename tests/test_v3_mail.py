import base64
from copy import deepcopy
import json
from types import SimpleNamespace

import pytest

from careerflow.v3_mail import V3MailService
from careerflow.v3_workflows import V3MailWorkflowEngine


def message(identity="m1", subject="Application received", body="Acme received your application for Backend Engineer."):
    return {"id": identity, "threadId": "thread1", "internalDate": "1797030000000",
            "payload": {"mimeType": "text/plain", "headers": [{"name": "Subject", "value": subject},
                        {"name": "From", "value": "recruiter@acme.test"}],
                        "body": {"data": base64.urlsafe_b64encode(body.encode()).decode()}}}


class Gmail:
    def __init__(self, values=None):
        self.values = values or [message()]
        self.searches, self.reads = 0, 0

    def search_messages(self, **kwargs):
        self.searches += 1
        assert kwargs["days"] <= 7 and kwargs["purpose"] in {"linkedin_alerts", "application_responses"}
        return {"messages": [{"id": m["id"]} for m in self.values], "has_more": False}

    def get_message(self, identity, **kwargs):
        self.reads += 1
        return deepcopy(next(m for m in self.values if m["id"] == identity))


class Domain:
    def __init__(self, path, gmail):
        self.data_dir, self.mail = path, gmail
        self.applications = [{"id": "r1", "kind": "opportunity", "profile_id": "private", "job_id": "j1", "status": "DISCOVERED"}]
        self.jobs_by_id = {"j1": {"id": "j1", "mode": "LIVE", "company_id": "acme", "company": "Acme", "title": "Backend Engineer", "requisition_id": "REQ-123"}}
        self.events, self.reviews, self.applications_updated = {}, {}, 0
        self.fail_before = self.fail_after = False

    def profile(self, identity): return {"id": identity, "kind": "private" if identity == "private" else "synthetic"}
    def runs(self): return deepcopy(self.applications)
    def run(self, identity): return deepcopy(next(r for r in self.applications if r["id"] == identity))
    def job(self, identity): return deepcopy(self.jobs_by_id[identity])
    def jobs(self): return list(self.jobs_by_id.values())
    def _mail_application(self, run):
        return {**self.job(run["job_id"]), "id": run["id"], "run_id": run["id"], "thread_ids": run.get("thread_ids", [])}
    def record_mail_events(self, events, review):
        if self.fail_before:
            self.fail_before = False
            raise RuntimeError("PRIVATE_BODY must never be an error payload")
        for value in events:
            if value["id"] not in self.events:
                self.events[value["id"]] = deepcopy(value)
                self.applications_updated += 1
        for value in review:
            self.reviews.setdefault(value["id"], deepcopy(value))
        if self.fail_after:
            self.fail_after = False
            raise RuntimeError("Failure after domain commit")
        return {"processed": len(events), "review": len(review)}
    def resolve_mail_review(self, event_id, run_id):
        if event_id in self.events:
            assert self.events[event_id]["run_id"] == run_id
            return
        value = self.reviews.pop(event_id)
        value["run_id"] = run_id
        self.events[event_id] = value
        self.applications_updated += 1


def setup(tmp_path, messages=None):
    gmail = Gmail(messages)
    domain = Domain(tmp_path, gmail)
    service = V3MailService(domain)
    return service, V3MailWorkflowEngine(service, mode="local"), domain, gmail


def test_second_sync_reuses_completed_processing_across_restart(tmp_path, monkeypatch):
    import careerflow.v3_mail as module
    original = module.normalize_response
    calls = []
    def parsed(*args):
        calls.append(True)
        return original(*args)
    monkeypatch.setattr(module, "normalize_response", parsed)
    service, engine, domain, gmail = setup(tmp_path)
    first = service.create_batch(); engine.start(first)
    first_counts = service.batch(first["id"])["counts"]
    assert first_counts["messages_newly_parsed"] == 1 and first_counts["parsed_receipts_reused"] == 0
    restored = V3MailService(domain); engine = V3MailWorkflowEngine(restored, mode="local")
    second = restored.create_batch(); engine.start(second)
    assert gmail.searches == 2 and gmail.reads == 1 and len(calls) == 1
    assert domain.applications_updated == 1
    assert restored.batch(second["id"])["counts"]["raw_cache_hits"] == 1
    assert restored.attempts(second["id"])[1]["artifact_reused"] == 1
    counts = restored.batch(second["id"])["counts"]
    assert counts["messages_newly_parsed"] == 0 and counts["parsed_receipts_reused"] == 1
    assert counts["processing_receipts_reused"] == 1 and counts["messages_delivered_this_batch"] == 0


@pytest.mark.parametrize("failure", ["fail_before", "fail_after"])
def test_parsed_output_survives_delivery_failure_without_reparse(tmp_path, failure):
    service, engine, domain, gmail = setup(tmp_path)
    setattr(domain, failure, True)
    batch = service.create_batch(); engine.start(batch)
    assert service.batch(batch["id"])["status"] == "PARTIAL"
    receipt_id = service.batch(batch["id"])["receipt_ids"][0]
    assert service._receipt(receipt_id)["state"] == "PARSED"
    assert service._receipt(receipt_id)["parse_count"] == 1
    restored = V3MailService(domain)
    second = restored.create_batch(); V3MailWorkflowEngine(restored, mode="local").start(second)
    assert restored.batch(second["id"])["status"] == "COMPLETE"
    assert restored._receipt(receipt_id)["parse_count"] == 1 and gmail.reads == 1
    assert domain.applications_updated == 1
    assert restored.batch(second["id"])["counts"]["messages_newly_parsed"] == 0
    assert restored.batch(second["id"])["counts"]["parsed_receipts_reused"] == 1
    assert restored.batch(second["id"])["counts"]["messages_delivered_this_batch"] == 1


def test_ambiguous_match_is_private_review_and_explicit_resolution_is_local(tmp_path):
    service, engine, domain, gmail = setup(tmp_path)
    domain.applications.append({**domain.applications[0], "id": "r2"})
    batch = service.create_batch(); engine.start(batch)
    review = service.review_items()[0]
    assert review["type"] == "APPLICATION_CONFIRMATION" and len(review["candidates"]) == 2
    assert not domain.events and "subject" not in review and "sender" not in review and "body" not in review
    with pytest.raises(ValueError): service.resolve_review(review["receipt_id"], "r1")
    service.resolve_review(review["receipt_id"], "r1", confirmed=True)
    assert gmail.searches == 1 and gmail.reads == 1 and service.review_items() == []
    observed = service.history()["observations"][0]
    assert observed["category"] == "USER_CONFIRMED_EMAIL_ASSOCIATION" and observed["application_confirmation_observed"]
    assert observed["applied_at"] is None and not service.history()["history_complete"]
    assert domain.run("r1")["status"] == "DISCOVERED"
    assert service.resolve_review(review["receipt_id"], "r1", confirmed=True)["duplicate"]


def test_unknown_or_synthetic_message_never_updates_application(tmp_path):
    service, engine, domain, _ = setup(tmp_path, [message(subject="Monthly news", body="New product offers. PRIVATE_BODY")])
    domain.applications[0]["thread_ids"] = ["thread1"]
    batch = service.create_batch(); engine.start(batch)
    assert not domain.events and service.review_items()[0]["type"] == "UNKNOWN"
    with pytest.raises(ValueError): service.resolve_review(batch["receipt_ids"][0] if batch["receipt_ids"] else service.batch(batch["id"])["receipt_ids"][0], "r1", confirmed=True)
    service.dismiss_review(service.review_items()[0]["receipt_id"], confirmed=True)
    assert not service.review_items()
    with pytest.raises(ValueError): service.create_batch(profile_id="synthetic")
    domain.jobs_by_id["j1"]["mode"] = "FIXTURE"
    assert service._applications("private") == []


def test_bounds_fail_before_any_gmail_call(tmp_path):
    service, _, _, gmail = setup(tmp_path)
    for kwargs in ({"days": 8}, {"max_messages": 6}, {"purpose": "all"}, {"purpose": "linkedin_alerts", "max_messages": 11}):
        with pytest.raises(ValueError): service.create_batch(**kwargs)
    assert gmail.searches == gmail.reads == 0


def test_native_mail_envelopes_never_include_mail_or_identifiers(tmp_path):
    service, _, _, _ = setup(tmp_path, [message(body="Acme received your application for Backend Engineer. PRIVATE_BODY private@example.test")])
    engine = V3MailWorkflowEngine(service, mode="diagrid")
    activities, workflows = {}, {}
    runtime = SimpleNamespace(register_activity=lambda fn, name: activities.update({name: fn}),
                              register_workflow=lambda fn, name: workflows.update({name: fn}))
    engine.register(runtime, object())
    assert set(workflows) == {"careerflow.mailbox.v3"}
    batch = service.create_batch()
    class Context:
        def set_custom_status(self, value): assert "PRIVATE_BODY" not in value
        def call_activity(self, name, input):
            assert set(input) == {"batch_id", "unit_id"}
            return activities[name](None, input)
    gen = engine.workflow(Context(), {"batch_id": batch["id"]}); result = None
    while True:
        try: result = gen.send(result)
        except StopIteration as done:
            assert done.value["status"] == "COMPLETE"
            break
        serialized = json.dumps(result)
        assert all(secret not in serialized for secret in ("PRIVATE_BODY", "private@example.test", "thread1", '"m1"', "Acme"))


def test_failed_wakeup_keeps_local_outbox_retry_visible(tmp_path):
    service, engine, _, _ = setup(tmp_path)
    service.event_flusher = lambda: (_ for _ in ()).throw(RuntimeError("outbox temporarily unavailable"))
    batch = service.create_batch(); engine.start(batch)
    assert service.batch(batch["id"])["counts"]["outbox_delivery_pending"] is True
    assert service.batch(batch["id"])["status"] == "PARTIAL"
    service.event_flusher = lambda: None
    service.run_activity(batch["id"], "finalize")
    assert service.batch(batch["id"])["status"] == "COMPLETE"


def test_pending_unscheduled_domain_outbox_is_not_reported_delivered(tmp_path):
    service, engine, domain, _ = setup(tmp_path)
    service.event_flusher = lambda: None
    domain.pending_mail_events = lambda: [{"event_ref": "opaque", "run_id": "not-scheduled"}]
    batch = service.create_batch(); engine.start(batch)
    assert service.batch(batch["id"])["counts"]["outbox_delivery_pending"] is True
    assert service.batch(batch["id"])["status"] == "PARTIAL"


def test_url_less_manual_opportunity_does_not_block_alert_import(tmp_path):
    service, _, domain, _ = setup(tmp_path)
    domain.import_job = lambda job: job
    alert = {"id": "alert1", "application_url": "https://www.linkedin.com/jobs/view/12345"}
    assert service._import_alert(alert)["id"] == "alert1"
    from careerflow.v3_discovery import V3DiscoveryService
    assert V3DiscoveryService._identity(domain.jobs_by_id["j1"])


def test_observed_matched_history_cannot_be_dismissed_as_ambiguous(tmp_path):
    service, engine, _, _ = setup(tmp_path)
    batch = service.create_batch(); engine.start(batch)
    with pytest.raises(ValueError, match="unconfirmed review"):
        service.dismiss_review(service.batch(batch["id"])["receipt_ids"][0], confirmed=True)
    assert len(service.history()["observations"]) == 1


def test_pending_local_delivery_survives_message_leaving_next_search_page(tmp_path):
    service, engine, domain, gmail = setup(tmp_path)
    domain.fail_before = True
    first = service.create_batch(); engine.start(first)
    receipt_id = service.batch(first["id"])["receipt_ids"][0]
    gmail.values = []
    restored = V3MailService(domain)
    second = restored.create_batch(); V3MailWorkflowEngine(restored, mode="local").start(second)
    assert restored.batch(second["id"])["counts"]["pending_local_replayed"] == 1
    assert restored.batch(second["id"])["counts"]["messages_found"] == 0
    assert restored._receipt(receipt_id)["parse_count"] == 1
    assert gmail.reads == 1 and domain.applications_updated == 1


def test_repeated_alert_counts_distinguish_existing_jobs_from_new_discoveries(tmp_path, monkeypatch):
    import careerflow.v3_mail as module
    service, engine, domain, gmail = setup(tmp_path)
    jobs = [{"id": "new1", "application_url": "https://www.linkedin.com/jobs/view/10001"},
            {"id": "j1", "application_url": "https://www.linkedin.com/jobs/view/10002"}]
    monkeypatch.setattr(module, "parse_linkedin_alert", lambda raw: deepcopy(jobs))
    imports = []
    def importer(job):
        imports.append(job["id"])
        return domain.jobs_by_id.setdefault(job["id"], deepcopy(job))
    service.job_importer = importer
    first = service.create_batch("linkedin_alerts"); engine.start(first)
    initial = service.batch(first["id"])["counts"]
    assert initial["opportunities_extracted"] == initial["opportunities_distinct"] == 2
    assert initial["opportunities_newly_imported"] == 1 and initial["existing_opportunities_reused"] == 1
    assert initial["opportunities_imported_this_batch"] == 2
    restored = V3MailService(domain, job_importer=importer)
    second = restored.create_batch("linkedin_alerts"); V3MailWorkflowEngine(restored, mode="local").start(second)
    repeated = restored.batch(second["id"])["counts"]
    assert repeated["opportunities_extracted"] == 2  # Backwards-compatible aggregate, explicitly labelled.
    assert repeated["opportunities_newly_imported"] == repeated["opportunities_imported_this_batch"] == 0
    assert repeated["existing_opportunities_reused"] == 2 and repeated["processing_receipts_reused"] == 1
    assert repeated["messages_newly_parsed"] == 0 and repeated["parsed_receipts_reused"] == 1
    assert len(imports) == 2 and gmail.reads == 1


def test_partial_alert_import_preserves_each_completed_job(tmp_path, monkeypatch):
    import careerflow.v3_mail as module
    service, engine, domain, _ = setup(tmp_path)
    jobs = [{"id": "new1"}, {"id": "new2"}]
    monkeypatch.setattr(module, "parse_linkedin_alert", lambda raw: deepcopy(jobs))
    calls, failed = [], [False]
    def importer(job):
        calls.append(job["id"])
        if job["id"] == "new2" and not failed[0]:
            failed[0] = True
            raise ValueError("Local record import interrupted")
        return domain.jobs_by_id.setdefault(job["id"], deepcopy(job))
    service.job_importer = importer
    first = service.create_batch("linkedin_alerts"); engine.start(first)
    assert service.batch(first["id"])["status"] == "PARTIAL"
    second = service.create_batch("linkedin_alerts"); engine.start(second)
    assert service.batch(second["id"])["status"] == "COMPLETE"
    assert calls == ["new1", "new2", "new2"]
    assert service.batch(second["id"])["counts"]["opportunities_newly_imported"] == 1
    assert service.batch(second["id"])["counts"]["existing_opportunities_reused"] == 1


def test_historical_batch_without_baseline_does_not_invent_incremental_counts(tmp_path):
    service, engine, _, _ = setup(tmp_path)
    batch = service.create_batch(); engine.start(batch)
    with service._db() as db:
        db.execute("DELETE FROM batch_receipts WHERE batch_id=?", (batch["id"],))
    service.run_activity(batch["id"], "finalize")
    counts = service.batch(batch["id"])["counts"]
    assert counts["incremental_metrics_available"] is False
    assert counts["messages_newly_parsed"] is None and counts["opportunities_newly_imported"] is None
    assert "cached receipt" in counts["aggregate_count_scope"]
