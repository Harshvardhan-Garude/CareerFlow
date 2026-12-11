import json
from collections import Counter
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from careerflow.v2_workflows import V2WorkflowEngine, WORKFLOW_NAMES, STAGES, safe_envelope
from careerflow.workflows import WorkflowEngine


class FakeService:
    def __init__(self, path, strategy="APPLY_FIRST"):
        self.data_dir = path
        self.strategy = strategy
        self.calls = Counter()
        self.cache = {}
        self.events = {}
        self.state = "CREATED"
        self.blocked = None
        self.consent = False
        self.private = False
        self.response = False
        self.followup = None
        self.approved = False
        self.fail_manual_once = False

    def envelope(self, run_id, status="READY", ok=True, ref=None, error=None):
        return {"ok":ok,"run_id":run_id,"status":status,"result_ref":ref,"error_code":error}

    def run_activity(self, run_id, stage):
        self.calls[stage] += 1
        if self.blocked == stage:
            return self.envelope(run_id,"BLOCKED",False,error="PROVIDER_AUTH_REQUIRED")
        if stage == "retrieve_evidence" and self.private and not self.consent:
            return self.envelope(run_id,"BLOCKED_PRIVATE_CONSENT",False,error="PRIVATE_CONSENT_REQUIRED")
        ref = self.cache.setdefault(stage, "artifact-"+stage)
        return self.envelope(run_id,self.strategy if stage == "strategy" else "READY",ref=ref)

    def persist_event(self, run_id, name, payload):
        ref = payload.get("id", "event-"+str(len(self.events)))
        self.events.setdefault(ref,(name,payload))
        if name == "response":
            self.response = True
            self.followup = "CANCELLED"
        return {"event_ref":ref}

    def apply_event(self, run_id, name, event_ref):
        _, payload = self.events[event_ref]
        if name == "private_consent":
            self.consent = True
        if name == "resume":
            self.blocked = None
        if name == "approval":
            self.approved = payload.get("approved",True)
            return self.envelope(run_id,"APPROVED" if self.approved else "CLOSED")
        if name == "manual_applied":
            if self.fail_manual_once:
                self.fail_manual_once = False
                return self.envelope(run_id,"AWAITING_APPROVAL",False,error="APPROVAL_REQUIRED")
            self.state = "APPLIED"
            return self.envelope(run_id,"APPLIED")
        if name == "response":
            self.state = "INTERVIEWING"
        return self.envelope(run_id,self.state)

    def transition(self, run_id, name, deadline=None):
        self.calls[name] += 1
        if name == "followup_wait" and not self.response:
            self.followup = "PENDING"
        if name == "followup_due" and not self.response:
            self.followup = "DUE"
        return self.envelope(run_id,self.state)


def setup_engine(tmp_path, **kwargs):
    service = FakeService(tmp_path,kwargs.pop("strategy","APPLY_FIRST"))
    engine = V2WorkflowEngine(service,mode="local",referral_seconds=20,followup_seconds=20,demo=True,**kwargs)
    run = {"id":"run-one","workflow_id":"cf-v2-run-one"}
    return service,engine,run


def test_local_replays_completed_stages_and_keeps_same_workflow(tmp_path):
    service,engine,run = setup_engine(tmp_path)
    assert engine.start(run) == run["workflow_id"]
    assert engine.status(run["id"])["phase"] == "AWAITING_APPROVAL"
    assert all(service.calls[name] == 1 for name in STAGES[1:8])
    replacement = V2WorkflowEngine(service,mode="local",referral_seconds=20,followup_seconds=20,demo=True)
    replacement.start(run)
    replacement.tick()
    assert all(service.calls[name] == 1 for name in STAGES[1:8])
    assert replacement.status(run["id"])["mode"] == "LOCAL"


def test_blocked_provider_has_no_blind_retry_and_resume_preserves_refs(tmp_path):
    service,engine,run = setup_engine(tmp_path)
    service.blocked = "analyze_fit"
    engine.start(run)
    engine.tick(); engine.tick()
    assert engine.status(run["id"])["phase"] == "AWAITING_RESUME"
    assert service.calls["analyze_fit"] == 1
    engine.event(run["id"],"resume",{"id":"retry-after-correction"})
    assert service.calls["analyze_fit"] == 2
    assert service.calls["retrieve_jd"] == 1
    assert engine.status(run["id"])["phase"] == "AWAITING_APPROVAL"


def test_private_consent_gate_precedes_model_calls(tmp_path):
    service,engine,run = setup_engine(tmp_path)
    service.private = True
    engine.start(run)
    assert service.calls["analyze_fit"] == 0
    assert engine.status(run["id"])["phase"] == "AWAITING_PRIVATE_CONSENT"
    engine.event(run["id"],"private_consent",{"approved":True,"id":"consent-1"})
    assert service.calls["analyze_fit"] == 1
    assert service.calls["retrieve_jd"] == 1


def test_review_gate_keeps_materials_available(tmp_path):
    service,engine,run = setup_engine(tmp_path,strategy="NEEDS_REVIEW")
    engine.start(run)
    assert service.calls["tailor_resume"] == service.calls["outreach"] == 1
    assert engine.status(run["id"])["phase"] == "AWAITING_RESUME"
    service.strategy = "APPLY_FIRST"
    engine.event(run["id"],"resume",{"id":"corrected-policy"})
    assert service.calls["retrieve_jd"] == 1
    assert engine.status(run["id"])["phase"] == "AWAITING_APPROVAL"


def test_referral_and_followup_deadlines_survive_local_replay(tmp_path):
    service,engine,run = setup_engine(tmp_path,strategy="REFERRAL_FIRST")
    engine.start(run)
    engine.event(run["id"],"referral_sent",{"id":"manual-sent"})
    original = engine.status(run["id"])["deadline"]
    replacement = V2WorkflowEngine(service,mode="local",referral_seconds=20,followup_seconds=20,demo=True)
    replacement.tick()
    assert replacement.status(run["id"])["deadline"] == original
    assert service.calls["referral_wait"] == 1
    replacement.tick(datetime.fromisoformat(original)+timedelta(seconds=1))
    assert service.calls["referral_timeout"] == 1
    replacement.event(run["id"],"approval",{"id":"approval-1","approved":True})
    replacement.event(run["id"],"manual_applied",{"id":"manual-1"})
    deadline = replacement.status(run["id"])["deadline"]
    replacement.tick(datetime.fromisoformat(deadline)+timedelta(seconds=1))
    assert service.followup == "DUE"
    assert replacement.status(run["id"])["phase"] == "COMPLETE"


def test_early_referral_and_duplicate_response_cancel_followup_once(tmp_path):
    service,engine,run = setup_engine(tmp_path,strategy="REFERRAL_FIRST")
    engine.start(run)
    engine.event(run["id"],"referral_response",{"id":"early-referral","private":"not-cloud"})
    engine.event(run["id"],"referral_sent",{"id":"sent"})
    engine.event(run["id"],"approval",{"id":"approval","approved":True})
    engine.event(run["id"],"manual_applied",{"id":"manual"})
    for _ in range(2):
        engine.event(run["id"],"response",{"id":"mail-synthetic-1","body":"private message"})
    assert service.followup == "CANCELLED"
    assert engine.status(run["id"])["phase"] == "COMPLETE"
    with engine._db() as db:
        assert db.execute("SELECT COUNT(*) FROM events WHERE name='response'").fetchone()[0] == 1
        serialized = json.dumps([dict(row) for row in db.execute("SELECT * FROM journal")])
    assert "private message" not in serialized and "not-cloud" not in serialized


def test_manual_confirmation_requires_reapproval_when_version_changes(tmp_path):
    service,engine,run = setup_engine(tmp_path)
    engine.start(run)
    engine.event(run["id"],"approval",{"approved":True,"id":"approve-old"})
    service.fail_manual_once = True
    engine.event(run["id"],"manual_applied",{"id":"stale-manual"})
    assert engine.status(run["id"])["phase"] == "AWAITING_APPROVAL"
    engine.event(run["id"],"approval",{"approved":True,"id":"approve-current"})
    engine.event(run["id"],"manual_applied",{"id":"manual-current"})
    assert engine.status(run["id"])["phase"] == "AWAITING_RESPONSE"


@pytest.mark.parametrize("kind,stage",[("discovery","discovery_search"),("mailbox","process_mail")])
def test_independent_discovery_and_mailbox_workflows(tmp_path,kind,stage):
    service,engine,run = setup_engine(tmp_path)
    engine.start(run,kind)
    assert service.calls == {stage:1}
    assert engine.status(run["id"])["phase"] == "COMPLETE"


def test_cloud_registration_is_separate_and_reference_only(tmp_path):
    service,engine,run = setup_engine(tmp_path)
    class Runtime:
        def __init__(self): self.activities={}; self.workflows={}
        def register_activity(self,fn,name): self.activities[name]=fn
        def register_workflow(self,fn,name): self.workflows[name]=fn
    runtime = Runtime()
    engine.register(runtime,SimpleNamespace())
    assert set(runtime.workflows) == set(WORKFLOW_NAMES.values())
    assert len([name for name in runtime.activities if '.stage.' in name]) == 9
    result = runtime.activities["careerflow.v2.stage.retrieve_jd"](None,{"run_id":run["id"]})
    assert set(result) == {"ok","run_id","status","result_ref","error_code"}
    assert all("v1" not in name for name in runtime.workflows)


def test_safe_envelope_drops_private_fields_and_rejects_private_paths():
    value = {"ok":True,"run_id":"r","status":"READY","result_ref":"opaque-ref","error_code":None,"resume":"PRIVATE"}
    assert "resume" not in safe_envelope(value,"r")
    value["result_ref"] = "C:/private/candidate/resume.tex"
    with pytest.raises(ValueError): safe_envelope(value,"r")


def test_v1_shared_registration_callback_without_history_change(tmp_path,monkeypatch):
    service = FakeService(tmp_path)
    order = []
    host = WorkflowEngine(service,mode="diagrid",registration_callback=lambda *_: order.append("v1-extension"))
    v2 = V2WorkflowEngine(service,host_engine=host)
    fake_runtime = SimpleNamespace(register_activity=lambda *a,**kw:None,register_workflow=lambda *a,**kw:None,start=lambda:order.append("start"))
    def configure():
        host.runtime = fake_runtime
        host.client = SimpleNamespace()
        order.append("v1-registered")
    monkeypatch.setattr(host,"_configure_dapr",configure)
    for key in ("DAPR_GRPC_ENDPOINT","DAPR_HTTP_ENDPOINT","DAPR_API_TOKEN"): monkeypatch.setenv(key,"synthetic")
    host.start_worker()
    assert v2.runtime is host.runtime and v2.client is host.client
    assert order == ["v1-registered","v1-extension","start"]


def test_cloud_outbox_only_transmits_opaque_refs(tmp_path):
    service,engine,run = setup_engine(tmp_path)
    engine.start(run)
    sent = []
    engine.mode="diagrid"
    engine.client=SimpleNamespace(raise_workflow_event=lambda *args,**kwargs:sent.append((args,kwargs)))
    engine.event(run["id"],"response",{"id":"mail-1","body":"PRIVATE"})
    assert sent[0][1] == {"data":{"event_ref":"mail-1"}}
    assert "PRIVATE" not in json.dumps(sent)


def test_checkpoint_exit_occurs_once_after_committed_result(tmp_path,monkeypatch):
    service,engine,run = setup_engine(tmp_path)
    service.blocked="analyze_fit"
    engine.start(run)
    monkeypatch.setenv("CAREERFLOW_ALLOW_CRASH","1")
    engine.arm_checkpoint(run["id"],"analyze_fit")
    class Exit(Exception): pass
    monkeypatch.setattr("os._exit",lambda code:(_ for _ in ()).throw(Exit(code)))
    with pytest.raises(Exit): engine.event(run["id"],"resume",{"id":"resume"})
    assert service.cache["analyze_fit"]
    replacement=V2WorkflowEngine(service,mode="local",referral_seconds=20,followup_seconds=20,demo=True)
    replacement.tick()
    assert replacement.status(run["id"])["phase"] == "AWAITING_APPROVAL"
    attempts=[a for a in replacement.status(run["id"])["attempts"] if a["stage"]=="analyze_fit"]
    assert attempts[-1]["artifact_reused"] == 1


def test_real_domain_local_referral_manual_and_mail_outbox(tmp_path):
    from careerflow.fixtures import build_fixtures
    from careerflow.llm import LLMService
    from careerflow.llm_budget import BudgetLedger
    from careerflow.memory import GraphMemory
    from careerflow.v2 import V2Service
    now=datetime(2026,12,11,tzinfo=timezone.utc)
    service=V2Service(tmp_path/"domain",llm=LLMService("offline",ledger=BudgetLedger(tmp_path/"mock-budget.sqlite3")),
                      memory_factory=lambda path:GraphMemory(path,mode="local"),clock=lambda:now)
    try:
        fixture=build_fixtures(now)
        job=service.import_job({**fixture["jobs"][3],"requirements_classified":True})
        service.save_policy("relay",next(p for p in fixture["policies"] if p["company_id"]=="relay"))
        run=service.create_run(job["id"])
        engine=V2WorkflowEngine(service,mode="local",referral_seconds=20,followup_seconds=20,demo=True)
        engine.start(run)
        assert engine.status(run["id"])["phase"]=="AWAITING_REFERRAL_SENT"
        engine.event(run["id"],"referral_sent",{"id":"sent-fixture"})
        engine.event(run["id"],"referral_response",{"id":"referral-fixture"})
        version=service.run(run["id"])["version"]
        engine.event(run["id"],"approval",{"id":"approval-fixture","approved":True,"version":version})
        engine.event(run["id"],"manual_applied",{"id":"manual-fixture","confirmation":True,"version":version})
        assert engine.status(run["id"])["phase"]=="AWAITING_RESPONSE"
        event={"id":"normalized-fixture-mail","mode":"FIXTURE","run_id":run["id"],"type":"INTERVIEW"}
        first=service.record_mail_events([event]); duplicate=service.record_mail_events([event])
        assert first["processed"]==1 and duplicate["duplicates"]==1
        engine.tick()
        assert service.run(run["id"])["followup_status"]=="CANCELLED"
        assert service.run(run["id"])["status"]=="INTERVIEWING"
        assert engine.status(run["id"])["phase"]=="COMPLETE"
        assert not service.pending_mail_events()
        assert len([e for e in service.timeline(run["id"]) if e["event"]=="mail_event" and e["details"].get("event_id")==event["id"]])==1
    finally:
        service.close()


def test_native_orchestrator_emits_only_opaque_activity_inputs(tmp_path):
    service,engine,run=setup_engine(tmp_path)
    workflows={}
    runtime=SimpleNamespace(register_activity=lambda *a,**k:None,
                            register_workflow=lambda fn,name:workflows.setdefault(name,fn))
    engine.register(runtime,SimpleNamespace())
    class Context:
        def set_custom_status(self,value): assert set(json.loads(value))=={"run_id","phase"}
        def call_activity(self,name,**kwargs):
            assert "retry_policy" not in kwargs
            assert set(kwargs["input"])=={"run_id"}
            return name
        def wait_for_external_event(self,name): return "wait:"+name
    generator=workflows[WORKFLOW_NAMES["opportunity"]](Context(),{"run_id":run["id"],"referral_seconds":20,"followup_seconds":20})
    result=None; operations=[]
    while True:
        command=generator.send(result)
        operations.append(command)
        if command=="wait:approval": break
        name=command.rsplit(".",1)[1]
        result=service.run_activity(run["id"],name) if ".stage." in command else service.transition(run["id"],name)
    assert operations[:7]==["careerflow.v2.stage."+name for name in STAGES[1:8]]
    assert operations[-2:]==["careerflow.v2.transition.approval_check","wait:approval"]


def test_official_policy_research_is_bounded_cached_and_unverified(tmp_path):
    import asyncio
    from careerflow.v2_discovery import V2Discovery
    calls=[]
    class PublicResearch:
        async def search(self,query,limit):
            calls.append(("search",query,limit))
            return {"provider":"mock","documents":[{"url":"https://unrelated.example/policy"},{"url":"https://ramp.com/careers/faq"}]}
        async def scrape(self,url):
            calls.append(("scrape",url))
            return {"provider":"mock","documents":[{"url":url,"markdown":"Our hiring process includes interviews. Ask recruiting about referral timing."}]}
    discovery=V2Discovery(tmp_path,retrieval=PublicResearch())
    job={"company_id":"ramp","description":"Public JD"}
    try:
        first=asyncio.run(discovery.research_policy(job))
    except Exception as exc:
        # Mock-only diagnostic; real provider exception bodies stay suppressed.
        raise AssertionError(f"Mock policy error: {type(exc.__context__).__name__}: {exc.__context__}") from exc
    second=asyncio.run(discovery.research_policy(job))
    assert [c[0] for c in calls]==["search","scrape"]
    assert calls[0][2]==2 and "site:ramp.com" in calls[0][1]
    assert calls[1][1]=="https://ramp.com/careers/faq"
    assert first["status"]=="UNKNOWN" and first["application_limit"] is None and first["referral_before_apply"] is None
    assert first["source_excerpt"] and second["research_cache_hit"]


def test_policy_uncertain_read_is_not_blindly_repeated(tmp_path):
    import asyncio
    from careerflow.v2_discovery import V2Discovery,DiscoveryError
    calls=[]
    class FailedResearch:
        async def search(self,query,limit):
            calls.append(query)
            raise RuntimeError("sensitive provider message")
    discovery=V2Discovery(tmp_path,retrieval=FailedResearch())
    for _ in range(2):
        with pytest.raises(DiscoveryError) as caught:
            asyncio.run(discovery.research_policy({"company_id":"ramp"}))
        assert "sensitive" not in str(caught.value)
    assert len(calls)==1


def test_live_harness_resume_preserves_evidence_and_worker_generation(tmp_path,monkeypatch):
    from pathlib import Path
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1]/"scripts"))
    from live_v2_demo import V2Demo,safe_detail
    env=tmp_path/"env"
    env.write_text("DAPR_API_TOKEN=synthetic\nDAPR_HTTP_ENDPOINT=synthetic\nDAPR_GRPC_ENDPOINT=synthetic\n",encoding="utf-8")
    output=tmp_path/"evidence.json"
    prior={"provider":"LIVE_DIAGRID","candidate":"SYNTHETIC","requests":[{"path":"/api/v2/state"}],
           "workers":[{"generation":3,"pid":1234}],"scenarios":{},"failure":{"type":"RuntimeError"},
           "budget_before":{"accounted_spend_usd":.001}}
    output.write_text(json.dumps(prior),encoding="utf-8")
    args=SimpleNamespace(resume=True,data_dir=str(tmp_path/"data"),output=str(output),env_file=str(env),
                         port=8011,referral_seconds=90,followup_seconds=90,max_output_tokens=1200)
    demo=V2Demo(args)
    assert demo.generation==3
    assert demo.report["requests"]==prior["requests"]
    assert demo.report["budget_before"]==prior["budget_before"]
    assert demo.report["prior_failures"]==[{"type":"RuntimeError"}]
    detail={"run":{"id":"r","workflow_id":"w","status":"READY","private":"SECRET"},
            "artifacts":{"analyze_fit":{"data":{"provider":"openai","mode":"LIVE","data":{"text":"SECRET"}}}},
            "timeline":[{"event":"activity_completed","details":{"stage":"analyze_fit","private":"SECRET"}}]}
    assert "SECRET" not in json.dumps(safe_detail(detail))


def test_new_human_intents_do_not_reuse_old_event_reference(tmp_path):
    from careerflow.llm import LLMService
    from careerflow.llm_budget import BudgetLedger
    from careerflow.v2 import V2Service
    service=V2Service(tmp_path/"domain",llm=LLMService("offline",ledger=BudgetLedger(tmp_path/"mock-budget.sqlite3")))
    try:
        job=service.import_job({"company":"Synthetic Example","title":"Backend Engineer","description":"Synthetic Python role","mode":"FIXTURE"})
        run=service.create_run(job["id"])
        first=service.persist_event(run["id"],"resume",{})
        second=service.persist_event(run["id"],"resume",{})
        assert first["event_ref"]!=second["event_ref"]
        stable=service.persist_event(run["id"],"resume",{"event_id":"reviewed-intent"})
        assert service.persist_event(run["id"],"resume",{"event_id":"reviewed-intent"})==stable
    finally:
        service.close()


def test_harness_preserves_first_crash_pair_after_later_cached_reassessment(monkeypatch):
    from pathlib import Path
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1]/"scripts"))
    from live_v2_demo import recovery_attempt_proof
    def attempt(stage,pid,ref,reused):
        return {"operation":"stage","stage":stage,"pid":pid,"result_ref":ref,"artifact_reused":reused}
    attempts=[attempt("retrieve_jd",101,"jd",0),attempt("research_policy",101,"policy",0),
              attempt("research_policy",202,"policy",1),attempt("analyze_fit",202,"fit",0),
              attempt("retrieve_jd",303,"jd",1),attempt("research_policy",303,"policy",1)]
    proof=recovery_attempt_proof(attempts,"research_policy")
    assert (proof["before_pid"],proof["after_pid"])==(101,202)
    assert proof["checkpoint_activity_attempts"]==3 and proof["checkpoint_artifact_reuses"]==2
    assert proof["jd_artifact_reuses"]==1
    with pytest.raises(AssertionError,match="changed or was recomputed"):
        recovery_attempt_proof(attempts+[attempt("research_policy",404,"different",0)],"research_policy")


def test_harness_existing_fired_checkpoint_never_rearms_or_waits_for_second_exit(monkeypatch):
    from pathlib import Path
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1]/"scripts"))
    import live_v2_demo
    demo=object.__new__(live_v2_demo.V2Demo)
    run={"id":"r","workflow_id":"w","job_id":"job","profile_id":"synthetic","status":"MATERIALS_READY"}
    requests=[]
    def request(method,path,payload=None):
        requests.append((method,path))
        assert method=="GET" and path=="/api/v2/state"
        return {"runs":[run]}
    demo.request=request
    demo.checkpoint_state=lambda run_id:{"stage":"research_policy","fired":1}
    assert demo.start_run("job","research_policy")==run
    snapshot={"requests":[],"unresolved_count":0,"attempt_count":0,"accounted_spend_usd":0}
    monkeypatch.setattr(live_v2_demo,"budget_snapshot",lambda:snapshot)
    demo.report={"scenarios":{},"pending_scenarios":{"research":{"before_pid":101,"before_budget":snapshot,"committed_budget":snapshot}}}
    demo.worker_pid=303
    demo.health=lambda:{"pid":303}
    demo.wait_checkpoint_exit=lambda *_:pytest.fail("Never wait for an already-fired fault")
    demo.boot=lambda:pytest.fail("Do not start an extra worker")
    demo.save=lambda:None
    attempts=[{"operation":"stage","stage":stage,"pid":pid,"result_ref":ref,"artifact_reused":reused}
              for stage,pid,ref,reused in [("retrieve_jd",101,"jd",0),("research_policy",101,"policy",0),
                                          ("research_policy",202,"policy",1),("research_policy",303,"policy",1)]]
    demo.wait_materials=lambda *_:{"run":{**run,"stages":{"outreach":{"result_ref":"outreach"}}},"workflow":{"attempts":attempts}}
    demo.recovery("job","research_policy","research")
    proof=demo.report["scenarios"]["research"]
    assert proof["result"]=="passed" and proof["after_pid"]==202 and proof["completion_pid"]==303
    assert all(method=="GET" for method,path in requests)


def test_harness_stale_referral_fixture_wakeup_cannot_approve(monkeypatch):
    from pathlib import Path
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1]/"scripts"))
    from live_v2_demo import V2Demo
    demo=object.__new__(V2Demo)
    demo.generation=7
    run={"id":"synthetic-run","strategy":"APPLY_FIRST","version":3}
    demo.detail=lambda _: {"run":run,"workflow":{"phase":"AWAITING_APPROVAL"}}
    events=[]
    demo.event_v2=lambda *args:events.append(args)
    demo.reassess_stale_referral_fixture(run)
    assert events==[(run,"approval",{"id":"fixture-policy-reassessment-7","version":-1,"approved":True})]
    run["referral_status"]="RECEIVED"
    demo.reassess_stale_referral_fixture(run)
    assert len(events)==1
