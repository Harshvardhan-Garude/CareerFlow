import base64
from datetime import datetime, timezone
import json
from types import SimpleNamespace

import pytest

from careerflow.career_history import CareerHistory
from careerflow.core import evaluate_policy
from careerflow.v2 import V2Service
from careerflow.v3_mail import V3MailService


NOW = datetime(2026, 12, 11, 18, tzinfo=timezone.utc)


@pytest.fixture
def setup(tmp_path):
    v2 = V2Service(tmp_path / "v2", llm=SimpleNamespace(provider="offline"), clock=lambda: NOW)
    profile = {"id": "private", "kind": "private", "history_complete": False, "existing_applications": [], "contacts": []}
    with v2.store.transaction() as db:
        v2.store.put(db, "profile", "private", profile)
    mail = V3MailService(v2, mail=SimpleNamespace())
    yield v2, mail, CareerHistory(v2, mail, clock=lambda: NOW)
    v2.close()


def record_run(v2, identity="r1", **changes):
    job = {"id": "job-"+identity, "mode": "LIVE", "company_id": "acme", "company": "Acme", "title": "Backend Engineer",
           "requisition_id": "REQ-"+identity.upper(), "application_url": "https://jobs.example.com/"+identity}
    job.update(changes.pop("job", {}))
    run = {"id": identity, "profile_id": "private", "kind": "opportunity", "job_id": job["id"], "status": "DISCOVERED", **changes}
    with v2.store.transaction() as db:
        v2.store.put(db, "job", job["id"], job)
        v2.store.put(db, "run", identity, run)
    return run, job


def receipt(mail, identity="receipt-1", *, body="Acme application for Backend Engineer", subject="Application received",
            profile="private", purpose="application_responses", thread="new-thread", mime="text/plain", sender="not-known@example.com"):
    raw = {"id": identity, "threadId": thread, "internalDate": str(int(NOW.timestamp()*1000)), "payload": {
        "mimeType": mime, "headers": [{"name":"Subject","value":subject},{"name":"From","value":sender}],
        "body":{"data":base64.urlsafe_b64encode(body.encode()).decode()}}}
    with mail._db() as db:
        db.execute("INSERT INTO receipts(id,profile_id,purpose,message_id,state,raw) VALUES(?,?,?,?,?,?)",
                   (identity,profile,purpose,identity,"FETCHED",json.dumps(raw)))
    return identity


def application(**changes):
    return {"company":"Acme", "title":"Backend Engineer", "applied_at":"2026-12-10", "confirmed":True, **changes}


def test_confirmation_is_explicit_and_missing_url_is_valid(setup):
    v2, mail, history = setup
    with pytest.raises(ValueError, match="Explicitly"):
        history.confirm(application(confirmed="true"))
    assert history.confirmed() == []
    result = history.confirm(application())
    assert result["record"]["application_url"] is None
    assert result["record"]["candidate_id"] == "private"
    assert not result["history_complete"] and not v2.profile("private")["history_complete"]
    assert history.confirm(application())["duplicate"]
    assert len(history.confirmed()) == 1


@pytest.mark.parametrize("changes", [{"company":""},{"company":"???"},{"company":"Unknown"},
    {"applied_at":"nonsense"},{"applied_at":None},{"applied_at":"1980-01-01"},{"applied_at":"2030-01-01"},
    {"application_url":"https://localhost/admin"},{"application_url":"https://"},
    {"application_url":"https://user:password@example.com/jobs"},{"application_url":"http://jobs.example.com/a"}])
def test_invalid_historical_facts_never_write(setup, changes):
    _, _, history = setup
    with pytest.raises(ValueError):
        history.confirm(application(**changes))
    assert history.confirmed() == []


def test_job_normalization_and_duplicate_history_count_one_quota_slot(setup):
    v2, _, history = setup
    _, job = record_run(v2)
    first = history.confirm(application(job_id=job["id"]))
    repeated = history.confirm(application(job_id=job["id"], requisition_id=job["requisition_id"],
                                           application_url=job["application_url"]+"?utm_source=mail"))
    assert repeated["duplicate"] and repeated["record"]["id"] == first["record"]["id"]
    with v2.store.connect() as db:
        records = v2._history(db, v2.profile("private"))
    policy={"status":"VERIFIED","application_limit":3,"window_days":30}
    evaluated=evaluate_policy(v2.profile("private"), {**job,"requisition_id":"different"}, policy, records, [], NOW)
    assert evaluated["used_slots"] == 1 and evaluated["remaining_slots"] == 2
    assert evaluated["status"] == "UNKNOWN"  # A review cannot make all history complete.


def test_profile_history_is_not_duplicated_and_synthetic_history_is_excluded(setup):
    v2, _, history = setup
    old={"id":"existing-application","company_id":"acme","requisition_id":"REQ-123","applied_at":"2026-12-10T00:00:00Z"}
    with v2.store.transaction() as db:
        profile=v2.profile("private"); profile["existing_applications"]=[old]
        v2.store.put(db,"profile","private",profile)
        v2.store.put(db,"history","synthetic-history",{**old,"candidate_id":"synthetic"})
    result=history.confirm(application(requisition_id="req-123"))
    assert result["duplicate"] and result["record"]["id"] == old["id"]
    assert history.confirmed() == []
    with v2.store.connect() as db:
        assert len(v2._history(db,v2.profile("private"))) == 1


def test_confirmed_same_url_same_utc_day_deduplicates_without_requisition(setup):
    _, _, history=setup
    first=history.confirm(application(application_url="https://jobs.example.com/a",applied_at="2026-12-09T20:00:00-08:00"))
    second=history.confirm(application(application_url="https://jobs.example.com/a?utm_source=email",applied_at="2026-12-10T04:00:00Z"))
    assert second["duplicate"] and first["record"]["id"]==second["record"]["id"]


def test_suggestions_rank_thread_then_requisition_without_mutating_records(setup):
    v2, mail, history=setup
    record_run(v2,"thread",thread_ids=["known-thread"])
    record_run(v2,"req")
    record_run(v2,"weak")
    record_run(v2,"synthetic",profile_id="synthetic")
    record_run(v2,"fixture",job={"mode":"FIXTURE"})
    rid=receipt(mail,body="Acme Backend Engineer REQ-REQ. Broken URL https:// and private note PRIVATE_BODY",thread="known-thread")
    before=mail._receipt(rid)
    result=history.suggestions(rid)
    assert [r["run_id"] for r in result["suggestions"]]==["thread","req","weak"]
    assert result["automatic_confirmation"] is False
    assert all(s["requires_confirmation"] and s["status"]=="PROPOSED_ASSOCIATION" for s in result["suggestions"])
    assert mail._receipt(rid)==before and not history.confirmed()
    assert all(r["status"]=="DISCOVERED" for r in v2.runs())
    assert "PRIVATE_BODY" not in json.dumps(result) and "not-known@example.com" not in json.dumps(result)


def test_html_application_link_matches_and_malformed_url_is_ignored(setup):
    v2,mail,history=setup
    _,job=record_run(v2)
    rid=receipt(mail,subject="Update",mime="text/html",body='<a href="https://">broken</a><a href="'+job["application_url"]+'?utm_source=email">View application</a>')
    result=history.suggestions(rid)
    assert result["suggestions"][0]["reasons"]==["Exact employer application URL"]


def test_verified_contact_and_recorded_application_time_are_review_signals(setup):
    v2,mail,history=setup
    with v2.store.transaction() as db:
        profile=v2.profile("private")
        profile["contacts"]=[{"company_id":"acme","email":"verified@example.com","verified":True},
                             {"company_id":"acme","email":"unverified@example.com","verified":False}]
        v2.store.put(db,"profile","private",profile)
    record_run(v2,"recent",applied_at="2026-12-10T00:00:00Z")
    record_run(v2,"old",applied_at="2026-01-01T00:00:00Z")
    rid=receipt(mail,subject="Recruiting update",body="Acme application update",sender="verified@example.com")
    result=history.suggestions(rid)
    assert [s["run_id"] for s in result["suggestions"]]==["recent","old"]
    assert result["suggestions"][0]["matching_score"]==6
    assert "Previously verified professional contact" in result["suggestions"][0]["reasons"]
    other=receipt(mail,"receipt-2",subject="Recruiting update",body="Acme application update",sender="unverified@example.com")
    assert history.suggestions(other)["suggestions"] == []


@pytest.mark.parametrize("profile,purpose", [("synthetic","application_responses"),("private","linkedin_alerts")])
def test_private_response_receipt_required_for_matching_and_confirmation(setup,profile,purpose):
    _,mail,history=setup
    rid=receipt(mail,profile=profile,purpose=purpose)
    with pytest.raises(ValueError,match="private application-response"):
        history.suggestions(rid)
    with pytest.raises(ValueError,match="private application-response"):
        history.confirm(application(receipt_id=rid))
    assert not history.confirmed()


def test_receipt_cannot_be_reassigned_to_different_historical_application(setup):
    _,mail,history=setup
    rid=receipt(mail)
    history.confirm(application(receipt_id=rid,requisition_id="REQ-001"))
    with pytest.raises(ValueError,match="different confirmed application"):
        history.confirm(application(receipt_id=rid,company="Another Employer",requisition_id="REQ-002"))
    assert len(history.confirmed())==1


@pytest.mark.parametrize("changes", [{"company":"Another"},{"title":"Different Role"},{"requisition_id":"conflicting"}])
def test_selected_real_job_must_match_confirmed_facts(setup,changes):
    v2,_,history=setup
    _,job=record_run(v2)
    with pytest.raises(ValueError):
        history.confirm(application(job_id=job["id"],**changes))
    assert not history.confirmed()


def test_private_dashboard_suggestions_are_per_receipt_and_demo_never_reads_them(monkeypatch):
    from careerflow import v3_api
    calls=[]
    def suggest(identity):
        calls.append(identity)
        if identity=="invalid":
            raise ValueError("PRIVATE_ERROR_TEXT")
        return {"suggestions":[{"run_id":"r1","requires_confirmation":True}]}
    mail=SimpleNamespace(review_items=lambda:[{"receipt_id":"valid"},{"receipt_id":"invalid"}],
                         history=lambda:{"history_complete":False},batches=lambda:[])
    state=SimpleNamespace(v2=object(),v3_discovery=object(),v3_mail=mail,career_history=SimpleNamespace(suggestions=suggest))
    request=SimpleNamespace(app=SimpleNamespace(state=state))
    monkeypatch.setattr(v3_api,"dashboard",lambda *a,**k:{"demo":k["demo"]})
    value=v3_api.daily(request,"private")
    assert value["mail_review_v3"][0]["history_suggestions"][0]["run_id"]=="r1"
    assert value["mail_review_v3"][1]["history_suggestions_status"]=="LOCAL_MATCHING_UNAVAILABLE"
    assert "PRIVATE_ERROR" not in json.dumps(value) and calls==["valid","invalid"]
    demo=v3_api.daily(request,"demo")
    assert "mail_review_v3" not in demo and calls==["valid","invalid"]
