from types import SimpleNamespace
import pytest
from careerflow.storage import digest
from careerflow.v2 import V2Service
from careerflow.v2_discovery import DiscoveryError

@pytest.fixture
def context(tmp_path):
    source=SimpleNamespace(retrieve_job=lambda job:{**job,"description":"A complete current official employer description."})
    service=V2Service(tmp_path,llm=SimpleNamespace(provider="offline"),discovery=source)
    job=service.import_job({"company_id":"synthetic-employer","company":"Synthetic Employer","title":"Engineer",
        "description":"Original verified description.","application_url":"https://example.test/jobs/123",
        "requisition_id":"123","mode":"LIVE","open_verified":True,"verification_status":"OPEN_VERIFIED"})
    run=service.create_run(job["id"])
    service.run_activity(run["id"],"retrieve_jd")
    service._blocked(run["id"],"analyze_fit","INPUT_TOO_LARGE")
    yield service,service.run(run["id"]),source
    service.close()

def test_legacy_retrieval_hash_is_byte_identical_without_revision(context):
    service,run,source=context
    assert service._stage_hash(run,"retrieve_jd")==digest({"stage":"retrieve_jd","job_id":run["job_id"]})

def test_refresh_changes_only_retrieval_key_and_preserves_artifacts_until_success(context):
    service,run,source=context
    old_ref=run["stages"]["retrieve_jd"]["result_ref"]
    before={stage:service._stage_hash(run,stage) for stage in ("retrieve_jd","retrieve_evidence","analyze_fit")}
    refreshed=service.refresh_retrieval(run["id"])
    assert refreshed["status"]=="BLOCKED" and refreshed["consent"] is None
    assert refreshed["stages"]==run["stages"]
    assert service._stage_hash(refreshed,"retrieve_jd")!=before["retrieve_jd"]
    for stage in ("retrieve_evidence","analyze_fit"):assert service._stage_hash(refreshed,stage)==before[stage]
    result=service.run_activity(run["id"],"retrieve_jd")
    assert result["ok"] and result["result_ref"]!=old_ref
    assert service.artifact(old_ref)["stage"]=="retrieve_jd"
    assert service.run(run["id"])["stages"]["retrieve_jd"]["result_ref"]==result["result_ref"]
    assert any(row["event"]=="retrieval_refresh_requested" for row in service.timeline(run["id"]))

def test_failed_refresh_keeps_old_attached_result(context):
    service,run,source=context
    service.refresh_retrieval(run["id"])
    def fail(job):raise DiscoveryError("PUBLIC_API_UNAVAILABLE",retryable=True)
    source.retrieve_job=fail
    assert not service.run_activity(run["id"],"retrieve_jd")["ok"]
    assert service.run(run["id"])["stages"]==run["stages"]

@pytest.mark.parametrize("attached",[True,False])
def test_completed_fit_cannot_be_refreshed_even_if_detached(context,attached):
    service,run,source=context
    with service.store.transaction() as db:
        ref=service.store.artifact(db,run["id"],"analyze_fit","old-fit",{"data":{"provider":"openai"}})
        if attached:
            run["stages"]["analyze_fit"]={"result_ref":ref}
            service.store.put(db,"run",run["id"],run)
    with pytest.raises(ValueError,match="completed assessment"):service.refresh_retrieval(run["id"])

@pytest.mark.parametrize("code",["MODEL_OUTCOME_UNKNOWN","MODEL_VALIDATION_FAILED"])
def test_prior_unknown_or_paid_failure_cannot_be_bypassed_by_later_input_failure(context,code):
    service,run,source=context
    service.audit(run["id"],"activity_blocked",{"stage":"analyze_fit","error_code":code})
    service._blocked(run["id"],"analyze_fit","INPUT_TOO_LARGE")
    with pytest.raises(ValueError,match="prior fit attempt"):service.refresh_retrieval(run["id"])

def test_unfinished_fit_cannot_be_refreshed(context):
    service,run,source=context
    service.audit(run["id"],"activity_started",{"stage":"analyze_fit"})
    with pytest.raises(ValueError,match="unfinished fit attempt"):service.refresh_retrieval(run["id"])

def test_nonblocked_run_is_not_refreshable(context):
    service,run,source=context
    with service.store.transaction() as db:
        run["status"]="MATERIALS_READY";service.store.put(db,"run",run["id"],run)
    with pytest.raises(ValueError,match="blocked pre-assessment"):service.refresh_retrieval(run["id"])
