from copy import deepcopy
from datetime import datetime, timezone
import json
from pathlib import Path
from types import SimpleNamespace
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from careerflow.memory import GraphMemory
from careerflow.referrals import ReferralService
from careerflow.v2 import V2Service
from careerflow.v3_api import router
from careerflow.career_map import career_map

NOW=datetime(2026,12,11,tzinfo=timezone.utc)
SECRET="DO_NOT_EXPOSE_CREDENTIAL_SENTINEL"
PRIVATE="PRIVATE_FACT_SENTINEL"

class NoModel:
    provider="offline"
    def structured(self,*args,**kwargs):raise AssertionError("No model calls for map")

@pytest.fixture
def context(tmp_path):
    service=V2Service(tmp_path/"v2",llm=NoModel(),memory_factory=lambda path:GraphMemory(path,"local"),clock=lambda:NOW)
    profile=deepcopy(service.profile("synthetic"))
    profile.update(id="private",name="Private Candidate",email="private@example.test",token=SECRET,
        contacts=[{"id":"same-contact","company_id":"example","name":"Legacy PUBLIC contact","role":"Engineer","email":"private@example.test"}],
        evidence=[{"id":"fact-1","claim":PRIVATE+" built reliable SQL services.","verified":True,"skills":["SQL"],"kind":"Experience"},
                  {"id":"fact-2","claim":"Developed a synthetic API demo.","verified":True,"skills":["Python"],"kind":"Project"}],skills=["SQL","Python"])
    service.upsert_profile(profile,kind="private")
    job=service.import_job({"company_id":"example","company":"Private Employer","title":"Private Engineer","requisition_id":"123",
        "application_url":"https://example.test/jobs/123?token=SECRET&email=person@example.test","description":"Required SQL and Python.",
        "requirements":["SQL","Python"],"mode":"LIVE","open_verified":True,"verification_status":"OPEN_VERIFIED",
        "raw_email":SECRET,"credentials":SECRET})
    run=service.create_run(job["id"],"private")
    output=service.data_dir/"outputs"/run["id"];output.mkdir(parents=True);pdf=output/"resume.pdf";pdf.write_bytes(b"%PDF-1.4\nfixture")
    with service.store.transaction() as db:
        material={"data":{"data":{"resume_claims":[{"evidence_id":"fact-1","text":PRIVATE}]},
                    "rendered":{"pdf_status":"COMPILED","pdf_path":str(pdf),"raw_tex":SECRET}}}
        ref=service.store.artifact(db,run["id"],"tailor_resume","material-v1",material)
        run["stages"]["tailor_resume"]={"result_ref":ref};service.store.put(db,"run",run["id"],run)
        db.execute("INSERT INTO mail_events VALUES(?,?,?)",("mail-private",run["id"],json.dumps({"body":SECRET,"subject":SECRET,"email":"private@example.test"})))
    referrals=ReferralService(service,memory_mode="local",clock=lambda:NOW)
    referrals.upsert_contact({"id":"same-contact","company_id":"example","name":"Public Professional","role":"Engineer","relevance":"ENGINEERING",
        "current_employer_verified":True,"source_url":"https://example.test/team","checked_at":NOW.isoformat(),
        "relationship_class":"PUBLIC_PROFESSIONAL","email":"professional@example.test","token":SECRET},"private")
    yield service,referrals,job,run,pdf
    referrals.close();service.close()

def check_integrity(value):
    ids=[node["id"] for node in value["nodes"]]
    assert len(ids)==len(set(ids))
    assert all(edge["source"] in ids and edge["target"] in ids for edge in value["edges"])
    assert len({edge["id"] for edge in value["edges"]})==len(value["edges"])

def test_private_graph_allowlist_actions_and_evidence_links(context):
    service,refs,job,run,pdf=context;value=career_map(service,refs,mode="private")
    encoded=json.dumps(value);check_integrity(value)
    assert PRIVATE in encoded and "Private Candidate" in encoded
    assert SECRET not in encoded and "private@example.test" not in encoded and "professional@example.test" not in encoded
    assert str(pdf) not in encoded and "pdf_path" not in encoded and "raw_tex" not in encoded
    actions=[action for node in value["nodes"] for action in node.get("actions",[])]
    assert {"kind":"run","label":"Review preparation","target":run["id"]} in actions
    assert any(action["kind"]=="resume" and action["target"]==f'/api/v2/runs/{run["id"]}/resume/pdf' for action in actions)
    assert any(edge["label"]=="Includes saved evidence" for edge in value["edges"])
    assert all("token=" not in action["target"] and "email=" not in action["target"] for action in actions)
    preparation=next(node for node in value["nodes"] if node["type"]=="Preparation")
    resume=next(node for node in value["nodes"] if node["type"]=="ResumeVersion")
    assert preparation["label"]=="Private Employer · Private Engineer"
    assert resume["label"]=="Private Employer · Resume v1" and resume["summary"]=="Private Engineer"

def test_public_contact_collision_does_not_inherit_legacy_knows(context):
    service,refs,*_=context;value=career_map(service,refs,mode="private")
    contacts=[node for node in value["nodes"] if node["type"]=="Contact"]
    assert len(contacts)==1 and contacts[0]["label"]=="Public Professional"
    assert not any(edge["label"]=="Confirmed relationship" for edge in value["edges"])
    assert any(edge["label"]=="Works at" and edge["source"]==contacts[0]["id"] for edge in value["edges"])

def test_redacted_is_actual_topology_without_identifying_fields(context):
    service,refs,job,run,pdf=context
    private=career_map(service,refs,mode="private");redacted=career_map(service,refs,mode="redacted")
    check_integrity(redacted);encoded=json.dumps(redacted)
    assert redacted["counts"]["nodes"]==private["counts"]["nodes"] and redacted["counts"]["edges"]==private["counts"]["edges"]
    for forbidden in (PRIVATE,SECRET,"Private Candidate","Private Employer","Private Engineer","SQL","Python","Public Professional",run["id"],job["id"],"https://","2026-12-11",str(pdf)):
        assert forbidden not in encoded
    assert redacted["checked_at"] is None and redacted["redacted"] is True
    assert all(set(node)=={"id","type","label","summary","details"} and not node["details"] for node in redacted["nodes"])
    assert "real local data" in redacted["description"]

def test_missing_or_outside_pdf_never_has_action(context):
    service,refs,job,run,pdf=context;pdf.unlink()
    assert not any(action["kind"]=="resume" for node in career_map(service,refs,mode="private")["nodes"] for action in node.get("actions",[]))
    with service.store.transaction() as db:
        ref=run["stages"]["tailor_resume"]["result_ref"];material=service.artifact(ref);material["data"]["rendered"]["pdf_path"]=str(Path(__file__).resolve())
        db.execute("UPDATE artifacts SET data=? WHERE ref=?",(json.dumps(material),ref))
    assert not any(action["kind"]=="resume" for node in career_map(service,refs,mode="private")["nodes"] for action in node.get("actions",[]))

def test_bounded_output_reports_omissions_and_no_dangling_edges(context):
    service,refs,*_=context;value=career_map(service,refs,mode="redacted",max_nodes=4,max_edges=2)
    check_integrity(value)
    assert len(value["nodes"])<=4 and len(value["edges"])<=2 and value["counts"]["omitted_nodes"]>0

def test_url_less_or_invalid_job_remains_visible_without_action(context):
    service,refs,job,run,pdf=context
    service.import_job({"company_id":"manual","company":"Manual Employer","title":"Pasted job", "description":"Only pasted text, no URL."})
    value=career_map(service,refs,mode="private")
    node=next(n for n in value["nodes"] if n["label"]=="Pasted job")
    assert not node.get("actions")

def test_confirmed_application_is_not_labeled_only_preparation(context):
    service,refs,job,run,pdf=context
    with service.store.transaction() as db:
        run.update(applied_at=NOW.isoformat(),status="APPLIED")
        service.store.put(db,"run",run["id"],run)
    value=career_map(service,refs,mode="private")
    node=next(n for n in value["nodes"] if any(a.get("target")==run["id"] for a in n.get("actions",[])))
    assert node["type"]=="Application" and node["label"]=="Private Employer · Private Engineer"

def test_demo_never_reads_private_graph_contact_mail_or_mutable_job(context,monkeypatch):
    service,refs,job,private,pdf=context
    run=service.create_run(job["id"],"synthetic")
    with service.store.transaction() as db:
        ref=service.store.artifact(db,run["id"],"retrieve_jd","fixture",{"data":{"job":{"company_id":"synthetic","company":"Synthetic Employer",
            "title":"Synthetic opportunity","requirements":["Python"],"mode":"FIXTURE","verification_status":"FIXTURE"}}})
        run["stages"]["retrieve_jd"]={"result_ref":ref};service.store.put(db,"run",run["id"],run)
    original=service.profile
    def profile(identity):assert identity=="synthetic";return original(identity)
    def forbidden(*args,**kwargs):raise AssertionError("Private state read in demo")
    monkeypatch.setattr(service,"profile",profile)
    for method in ("_graph_context","job","jobs","runs","mail_review"):monkeypatch.setattr(service,method,forbidden)
    monkeypatch.setattr(refs,"_graph",forbidden);monkeypatch.setattr(refs,"contacts",forbidden)
    value=career_map(service,refs,mode="demo");encoded=json.dumps(value)
    assert PRIVATE not in encoded and SECRET not in encoded and "Private Employer" not in encoded
    assert value["provider"]=="LOCAL synthetic projection" and "Synthetic opportunity" in encoded
    assert not any(node.get("actions") for node in value["nodes"])
    assert next(node for node in value["nodes"] if node["type"]=="Preparation")["label"]=="Synthetic Employer · Synthetic opportunity"

@pytest.mark.parametrize("mode",["local","relate"])
def test_actual_export_queries_graph_and_preserves_typed_edges(tmp_path,mode):
    memory=GraphMemory(tmp_path/(mode+".rl"),mode)
    try:
        memory.sync_snapshot({"candidate":{"id":"candidate","skills":["Python"],"evidence":[{"id":"same","kind":"Project","claim":"Example","skills":["Python"]}]},
            "jobs":[{"id":"same","company_id":"same","company":"Example","requirements":["Python"]}]})
        exported=memory.export_graph()
        assert {node["type"] for node in exported["nodes"]}>={"Candidate","Project","Job","Company","Skill"}
        assert len({node["key"] for node in exported["nodes"]})==len(exported["nodes"])
        assert any(edge["relation"]=="HAS_PROJECT" for edge in exported["edges"])
        if mode=="relate":
            assert exported["provider"]=="Neo4j Relate"
            assert memory._snapshot=={}  # native export cannot be a cached reconstruction
        limited=memory.export_graph(max_nodes=2,max_edges=1)
        assert limited["omitted_nodes"]>0
        assert all(edge["source"] in {node["key"] for node in limited["nodes"]} and edge["target"] in {node["key"] for node in limited["nodes"]} for edge in limited["edges"])
    finally:memory.close()

def test_map_endpoint_no_store_mode_validation_and_constant_errors(context,monkeypatch):
    service,refs,*_=context;app=FastAPI();app.include_router(router);app.state.v2=service;app.state.referrals=refs
    with TestClient(app) as client:
        result=client.get('/api/v3/career-map')
        assert result.status_code==200 and result.json()["mode"]=="redacted" and result.headers["cache-control"]=="no-store"
        invalid=client.get('/api/v3/career-map?mode='+SECRET)
        assert invalid.status_code==422 and SECRET not in invalid.text
        monkeypatch.setattr(service,"profile",lambda _: (_ for _ in ()).throw(RuntimeError(SECRET)))
        error=client.get('/api/v3/career-map')
        assert error.status_code==409 and SECRET not in error.text and error.headers["cache-control"]=="no-store"
