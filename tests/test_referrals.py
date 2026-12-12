"""Synthetic privacy, consent, graph and lifecycle invariants; no live calls."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import json
from types import SimpleNamespace
import pytest
from careerflow.memory import GraphMemory
from careerflow.referrals import ReferralService, STAGES
from careerflow.referral_demo import create_referral_demo
from careerflow.referral_workflows import ReferralWorkflowEngine, safe_envelope, referral_plan, WORKFLOW_NAME
from careerflow.v2 import V2Service

NOW = datetime(2026, 12, 11, tzinfo=timezone.utc)
class NoModel:
    provider = "offline"
    def structured(self, *a, **k): raise AssertionError("No model is authorized in referral tests")
class Clock:
    def __init__(self): self.now = NOW
    def __call__(self): return self.now
    def advance(self, seconds): self.now += timedelta(seconds=seconds)
@pytest.fixture
def context(tmp_path):
    clock = Clock()
    v2 = V2Service(tmp_path / "v2", llm=NoModel(), memory_factory=lambda p: GraphMemory(p, "local"), clock=clock)
    service = ReferralService(v2, memory_mode="local", clock=clock)
    run = create_referral_demo(service, "fixture_lifecycle", wait_seconds=20, followup_seconds=30)
    engine = ReferralWorkflowEngine(service)
    yield service, engine, run, clock
    service.close(); v2.close()

def reviewed(service, engine, run):
    engine.start(run); current=service.run(run["id"])
    engine.event(run["id"], "draft_reviewed", {"id":"review", "confirmed":True, "version":current["version"], "draft_hash":current["draft_hash"]})
def sent(service, engine, run):
    reviewed(service, engine, run)
    return engine.event(run["id"], "outreach_sent", {"id":"sent", "confirmed":True, "simulated":True, "channel":"EMAIL"})

def test_preparation_does_not_start_wait_or_call_provider(context):
    s,e,r,c=context; e.start(r); d=s.detail(r["id"])
    assert d["run"]["status"]=="AWAITING_OUTREACH_REVIEW"
    assert d["run"]["deadline"] is None and d["run"]["outreach_sent_at"] is None
    assert set(d["artifacts"])==set(STAGES)
    assert d["artifacts"]["draft"]["send_status"]=="UNSENT"
    assert d["artifacts"]["hunter"]["status"]=="NOT_REQUESTED"
    assert len(d["artifacts"]["draft"]["linkedin"])<=300

@pytest.mark.parametrize("body", [{"confirmed":True,"channel":"EMAIL","simulated":True},{"confirmed":False,"channel":"EMAIL","simulated":True}])
def test_sending_requires_current_draft_review(context,body):
    s,e,r,c=context; e.start(r); e.event(r["id"],"outreach_sent",body)
    assert s.run(r["id"])["deadline"] is None

def test_actual_confirmation_is_separate_from_draft_review(context):
    s,e,r,c=context; reviewed(s,e,r)
    assert s.run(r["id"])["status"]=="AWAITING_OUTREACH_CONFIRMATION"
    assert s.run(r["id"])["deadline"] is None
    e.event(r["id"],"outreach_sent",{"confirmed":True,"channel":"EMAIL"})
    assert s.run(r["id"])["deadline"] is None

def test_restart_preserves_deadline_artifacts_and_paid_result(context):
    s,e,r,c=context
    class Hunter:
        calls=0
        def find_email(self, contact, run_id):
            self.calls+=1
            return {"result_id":"hunter-committed", "email":"synthetic@example.test", "verification_status":"UNKNOWN", "credits_used":1}
    h=Hunter();s.hunter=h
    with s._db() as db:
        run=s._get(db,"run",r["id"]);run["hunter_lookup"]=True;s._put(db,"run",r["id"],run)
    sent(s,e,r);before=s.detail(r["id"]);s.close()
    again=ReferralService(s.v2,data_dir=s.directory,memory_mode="local",clock=c,hunter=h)
    replay=ReferralWorkflowEngine(again);replay.tick();after=again.detail(r["id"])
    assert after["run"]["workflow_id"]==before["run"]["workflow_id"]
    assert after["run"]["deadline"]==before["run"]["deadline"]
    assert after["run"]["stage_refs"]==before["run"]["stage_refs"]
    assert h.calls==1
    result=again.run_activity(r["id"],"hunter")
    assert result["result_ref"]==before["run"]["stage_refs"]["hunter"] and h.calls==1
    assert "@" not in json.dumps(result)
    again.close()

def test_referral_response_reassesses_then_followup_cancelled_exactly_once(context):
    s,e,r,c=context;sent(s,e,r)
    body={"id":"referral-msg", "confirmed":True,"outcome":"RECEIVED"}
    e.event(r["id"],"referral_response",body);e.event(r["id"],"referral_response",body)
    assert s.run(r["id"])["status"]=="READY_TO_APPLY"
    e.event(r["id"],"application_confirmed",{"id":"apply", "confirmed":True,"simulated":True})
    assert s.run(r["id"])["status"]=="WAITING_FOR_RESPONSE"
    response={"id":"interview-msg","confirmed":True,"outcome":"INTERVIEWING"}
    before=s.detail(r["id"])["event_counts"]["events_processed"]
    e.event(r["id"],"response",response);e.event(r["id"],"response",response)
    after=s.detail(r["id"])
    assert after["event_counts"]["events_processed"]==before+1
    assert after["run"]["status"]=="INTERVIEWING" and after["run"]["followup_status"]=="CANCELLED"
    assert after["run"]["deadline"] is None
    c.advance(100);e.tick();assert s.run(r["id"])["status"]=="INTERVIEWING"


@pytest.mark.parametrize("name,payload,expected",[
    ("response",{"outcome":"OFFER"},"OFFER"),
    ("response",{"outcome":"REJECTED"},"REJECTED"),
    ("close",{},"CLOSED"),
])
def test_post_interview_tracking_preserves_completed_workflow_and_deduplicates(context,name,payload,expected):
    s,e,r,c=context;sent(s,e,r)
    e.event(r["id"],"referral_response",{"id":"referred","confirmed":True,"outcome":"RECEIVED"})
    e.event(r["id"],"application_confirmed",{"id":"applied","confirmed":True,"simulated":True})
    e.event(r["id"],"response",{"id":"interview","confirmed":True,"outcome":"INTERVIEWING"})
    before=s.detail(r["id"])
    native=ReferralWorkflowEngine(s,mode="diagrid")
    def forbidden(*args,**kwargs):pytest.fail("Completed workflow must not be signaled, scheduled or queried")
    native.client=SimpleNamespace(raise_workflow_event=forbidden,schedule_new_workflow=forbidden,get_workflow_state=forbidden)
    body={"id":"final-outcome","confirmed":True,**payload}
    first=native.event(r["id"],name,body);second=native.event(r["id"],name,body)
    after=s.detail(r["id"])
    assert first["local_tracking_update"] and second["local_tracking_update"]
    assert after["run"]["status"]==expected and after["run"]["deadline"] is None
    assert after["run"]["followup_status"]=="CANCELLED"
    assert after["run"]["workflow_id"]==before["run"]["workflow_id"]
    assert after["run"]["stage_refs"]==before["run"]["stage_refs"] and after["attempts"]==before["attempts"]
    assert after["event_counts"]["events_processed"]==before["event_counts"]["events_processed"]+1
    assert not s.pending_events(r["id"])


def test_post_interview_invalid_or_unconfirmed_response_reports_error(context):
    s,e,r,c=context;sent(s,e,r)
    e.event(r["id"],"referral_response",{"confirmed":True,"outcome":"RECEIVED"})
    e.event(r["id"],"application_confirmed",{"confirmed":True,"simulated":True})
    e.event(r["id"],"response",{"confirmed":True,"outcome":"INTERVIEWING"})
    for body,code in [({"id":"invalid","confirmed":True,"outcome":"REPLIED"},"FINAL_INTERVIEW_OUTCOME_REQUIRED"),
                      ({"id":"unconfirmed","confirmed":False,"outcome":"OFFER"},"MATCHED_APPLICATION_RESPONSE_REQUIRED")]:
        with pytest.raises(ValueError,match=code):e.event(r["id"],"response",body)
    assert s.run(r["id"])["status"]=="INTERVIEWING" and not s.pending_events(r["id"])

def test_timeout_reassesses_and_stale_timer_cannot_expire_extended_wait(context):
    s,e,r,c=context;sent(s,e,r);old=s.run(r["id"])["deadline"]
    e.event(r["id"],"wait_longer",{"confirmed":True,"hours":48})
    c.advance(30);s.timeout(r["id"],old)
    assert s.run(r["id"])["status"]=="WAITING_FOR_REFERRAL"
    c.advance(172800);e.tick()
    assert s.run(r["id"])["referral_status"]=="TIMEOUT"
    assert s.run(r["id"])["status"]=="READY_TO_APPLY"

def test_required_referral_timeout_holds(context):
    s,e,r,c=context
    policy=s.v2.policy("referral-verification");s.v2.save_policy("referral-verification",{**policy,"referral_before_apply":True})
    sent(s,e,r);c.advance(21);e.tick()
    assert s.run(r["id"])["status"]=="HOLD"

def test_closed_job_cancels_pending_actions(context):
    s,e,r,c=context;sent(s,e,r)
    job=s.v2.job(r["job_id"]);s.v2.import_job({**job,"active":False,"verification_status":"CLOSED"})
    c.advance(21);e.tick()
    assert s.run(r["id"])["status"]=="CLOSED" and s.run(r["id"])["deadline"] is None
    assert s.run(r["id"])["followup_status"]=="CANCELLED"

def test_duplicate_event_identifier_with_changed_type_rejected(context):
    s,e,r,c=context
    s.persist_event(r["id"],"close",{"id":"one","confirmed":True})
    with pytest.raises(ValueError):s.persist_event(r["id"],"resume",{"id":"one","confirmed":True})

def test_changed_contact_or_candidate_invalidates_outreach_review(context):
    s,e,r,c=context;e.start(r);run=s.run(r["id"])
    contact=s.contact(r["contact_id"],"synthetic");s.upsert_contact({**contact,"role":"Changed professional role"},"synthetic")
    e.event(r["id"],"draft_reviewed",{"confirmed":True,"version":run["version"],"draft_hash":run["draft_hash"]})
    assert s.run(r["id"])["status"]=="AWAITING_OUTREACH_REVIEW"

def test_private_lifecycle_cannot_use_accelerated_timers(context):
    s,e,r,c=context;profile=deepcopy(s.v2.profile("synthetic"));profile["id"]="private";s.v2.upsert_profile(profile,kind="private")
    with pytest.raises(ValueError):s.create(r["job_id"],"private",r["contact_id"],synthetic=False,demo_wait_seconds=5)

def test_unknown_policy_never_becomes_ready_after_response(context):
    s,e,r,c=context;policy=s.v2.policy("referral-verification");s.v2.save_policy("referral-verification",{**policy,"status":"UNKNOWN"})
    sent(s,e,r);e.event(r["id"],"referral_response",{"confirmed":True,"outcome":"RECEIVED"})
    assert s.run(r["id"])["status"]=="NEEDS_REVIEW"

def test_safe_cloud_envelope_rejects_private_fields(context):
    s,e,r,c=context;safe=s.run_activity(r["id"],"research")
    assert safe_envelope(safe,r["id"])
    with pytest.raises(ValueError):safe_envelope({**safe,"email":"hidden@example.test"},r["id"])

def test_cross_run_event_reference_cannot_be_applied(context):
    s,e,r,c=context;other=create_referral_demo(s,"fixture_lifecycle")
    ref=s.persist_event(r["id"],"close",{"confirmed":True})
    with pytest.raises(ValueError):s.apply_event(other["id"],ref)

def test_new_workflow_registration_does_not_start_work(context):
    s,e,r,c=context
    class Runtime:
        def __init__(self):self.names=[]
        def register_activity(self,fn,name):self.names.append(name)
        def register_workflow(self,fn,name):self.names.append(name)
    host=SimpleNamespace(mode="diagrid",started=False,registration_callback=None)
    engine=ReferralWorkflowEngine(s,host_engine=host);runtime=Runtime();host.registration_callback(runtime,object())
    assert WORKFLOW_NAME in runtime.names and len(runtime.names)==11
    assert s.run(r["id"])["scheduled"] is False

@pytest.mark.parametrize("mode",["local","relate"])
def test_actual_graph_distinguishes_public_connected_and_known(context,mode):
    s,e,r,c=context;s.close();s.memory_mode=mode
    warm=s.contact(r["contact_id"],"synthetic")
    for identity,relationship,source in [("public","PUBLIC_PROFESSIONAL","PUBLIC_RESEARCH"),("connected","LINKEDIN_CONNECTION","LINKEDIN_CSV")]:
        s.upsert_contact({**warm,"id":identity,"name":"Professional "+identity,"relationship_class":relationship,"relationship_confirmed":False,"source":source},"synthetic")
    result=s.rank_contacts(r["job_id"],"synthetic")
    rows={x["id"]:x for x in result["contacts"]}
    assert rows[r["contact_id"]]["graph_relationship"]=="KNOWN"
    assert rows["connected"]["graph_relationship"]=="CONNECTED"
    assert rows["public"]["graph_relationship"]=="PUBLIC"
    assert rows[r["contact_id"]]["priority_score"]>rows["connected"]["priority_score"]>rows["public"]["priority_score"]
    if mode=="relate":assert result["memory"]["provider"]=="Neo4j Relate"

def test_unverified_or_stale_employer_is_not_recommended(context):
    s,e,r,c=context;contact=s.contact(r["contact_id"],"synthetic")
    s.upsert_contact({**contact,"current_employer_verified":False},"synthetic")
    assert s.rank_contacts(r["job_id"],"synthetic")["contacts"]==[]
    s.upsert_contact({**contact,"checked_at":(NOW-timedelta(days=91)).isoformat()},"synthetic")
    assert s.rank_contacts(r["job_id"],"synthetic")["contacts"]==[]

def test_relationship_upgrade_requires_explicit_evidence(context):
    s,e,r,c=context;contact=s.contact(r["contact_id"],"synthetic")
    with pytest.raises(ValueError):s.upsert_contact({**contact,"evidence_refs":[]},"synthetic")
    with pytest.raises(ValueError):s.upsert_contact({**contact,"relationship_confirmed":False},"synthetic")

def test_unexpected_exception_text_never_crosses_activity_boundary(context, monkeypatch):
    s,e,r,c=context
    def broken(*args): raise RuntimeError("private@example.test credential=secret")
    monkeypatch.setattr(s,"apply_event",broken)
    result=e._execute(r["id"],"event","event-id")
    assert result["error_code"]=="ACTIVITY_REVIEW_REQUIRED"
    assert "secret" not in json.dumps(result) and "@" not in json.dumps(result)

def test_fixture_research_does_not_invoke_external_layer(context):
    s,e,r,c=context
    class Research:
        def company_context(self,*args):raise AssertionError("No external layer for fixture")
    s.research=Research()
    assert s.run_activity(r["id"],"research")["ok"]

def test_current_history_blocks_even_with_linked_preparation(context,monkeypatch):
    s,e,r,c=context
    profile=deepcopy(s.v2.profile("synthetic"));profile["id"]="private"
    job=s.v2.job(r["job_id"])
    profile["existing_applications"]=[{"company_id":job["company_id"],"requisition_id":job["requisition_id"],"applied_at":NOW.isoformat()}]
    s.v2.upsert_profile(profile,kind="private")
    monkeypatch.setattr(s.v2,"run",lambda _: {"id":"prep"})
    monkeypatch.setattr(s.v2,"_assessment",lambda _: {"strategy":"APPLY_FIRST","eligibility":{"status":"ELIGIBLE"}})
    assessment=s._assessment({**r,"profile_id":"private","synthetic":False,"preparation_run_id":"prep"},job)
    assert assessment["strategy"]=="HOLD" and assessment["eligibility"]["status"]=="INELIGIBLE"

def test_committed_hunter_demo_reuses_private_result_without_lookup(context):
    s,e,r,c=context
    profile=deepcopy(s.v2.profile("synthetic"));profile["id"]="private";s.v2.upsert_profile(profile,kind="private")
    contact=s.contact(r["contact_id"],"synthetic");s.upsert_contact({**contact,"id":"public-source","relationship_class":"PUBLIC_PROFESSIONAL"},"private")
    s.attach_hunter_result("public-source",{"result_id":"real-result","email":"synthetic@example.test","verification_status":"ACCEPT_ALL"},"private")
    class Hunter:
        def find_email(self,*args,**kwargs):raise AssertionError("Paid lookup must not run")
    s.hunter=Hunter()
    demo=create_referral_demo(s,"public_committed_hunter",job_id=r["job_id"],contact_id="public-source")
    e.start(demo)
    assert s.detail(demo["id"])["artifacts"]["hunter"]["result_id"]=="real-result"
    assert s.contact(demo["contact_id"],"synthetic")["relationship_class"]=="PUBLIC_PROFESSIONAL"

def linked_private_preparation(service, run):
    profile=deepcopy(service.v2.profile("synthetic"));profile["id"]="private";service.v2.upsert_profile(profile,kind="private")
    prep={"id":"private-prep","kind":"opportunity","profile_id":"private","job_id":run["job_id"],"status":"MATERIALS_READY","referral_status":"NOT_SENT","followup_status":"WAITING","version":1,"stages":{}}
    with service.v2.store.transaction() as db:service.v2.store.put(db,"run",prep["id"],prep)
    return {**run,"profile_id":"private","synthetic":False,"preparation_run_id":prep["id"]}

def test_linked_received_event_is_idempotent_and_uses_existing_outbox(context):
    s,e,r,c=context;private=linked_private_preparation(s,r)
    for _ in range(2):s._sync_linked_event(private,"referral_response",{"outcome":"RECEIVED"},"event-one")
    assert s.v2.run("private-prep")["referral_status"]=="RECEIVED"
    assert len(s.v2.pending_mail_events())==1
    assert s.v2.pending_mail_events()[0]["event_name"]=="referral_response"
    with s.v2.store.connect() as db:assert db.execute("SELECT count(*) FROM mail_events").fetchone()[0]==1

def test_linked_decline_is_never_mislabeled_received(context):
    s,e,r,c=context;private=linked_private_preparation(s,r)
    for _ in range(2):s._sync_linked_event(private,"referral_response",{"outcome":"DECLINED"},"event-decline")
    assert s.v2.run("private-prep")["referral_status"]=="DECLINED"
    assert not s.v2.pending_mail_events()

def test_linked_response_and_closure_cancel_existing_followup(context):
    s,e,r,c=context;private=linked_private_preparation(s,r)
    s._sync_linked_event(private,"response",{"outcome":"INTERVIEWING"},"event-response")
    assert s.v2.run("private-prep")["followup_status"]=="CANCELLED"
    s._sync_linked_event(private,"close",{},"event-close")
    assert s.v2.run("private-prep")["status"]=="CLOSED"

def test_synthetic_never_updates_private_linked_preparation(context):
    s,e,r,c=context;private=linked_private_preparation(s,r)
    s._sync_linked_event({**private,"synthetic":True},"referral_response",{"outcome":"RECEIVED"},"event-synthetic")
    assert s.v2.run("private-prep")["referral_status"]=="NOT_SENT"

def test_employer_recheck_never_falls_back_to_paid_retrieval(context,monkeypatch):
    s,e,r,c=context;job={**s.v2.job(r["job_id"]),"application_url":"https://jobs.ashbyhq.com/example/123"}
    s.v2.discovery=SimpleNamespace(_ats_jobs=None)
    monkeypatch.setattr(s.v2.discovery,"_ats_jobs",lambda *args:[])
    with pytest.raises(ValueError,match="EMPLOYER_RECHECK_INCOMPLETE"):s._free_recheck(job)

def test_free_recheck_retries_only_bounded_transient_errors(context,monkeypatch):
    from careerflow.v2_discovery import DiscoveryError
    s,e,r,c=context;job={**s.v2.job(r["job_id"]),"application_url":"https://jobs.ashbyhq.com/example/123"};calls=[]
    s.v2.discovery=SimpleNamespace(_ats_jobs=None)
    def transient(*args):calls.append(1);raise DiscoveryError("PUBLIC_API_UNAVAILABLE",retryable=True)
    monkeypatch.setattr(s.v2.discovery,"_ats_jobs",transient)
    with pytest.raises(DiscoveryError):s._free_recheck(job)
    assert len(calls)==2
    calls.clear()
    def unauthorized(*args):calls.append(1);raise DiscoveryError("PUBLIC_API_REJECTED",retryable=False)
    monkeypatch.setattr(s.v2.discovery,"_ats_jobs",unauthorized)
    with pytest.raises(DiscoveryError):s._free_recheck(job)
    assert len(calls)==1
