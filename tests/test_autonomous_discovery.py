from copy import deepcopy
from datetime import datetime, timezone, timedelta
import json
from types import SimpleNamespace

import pytest

from careerflow.autonomous_discovery import AutonomousDiscoveryService, rank_opportunity
from careerflow.autonomous_workflows import AutonomousWorkflowEngine, autonomous_plan
from careerflow.v3_discovery import V3DiscoveryService

NOW=datetime(2026,12,11,22,tzinfo=timezone.utc)
PROFILE={"id":"private","kind":"private","name":"PRIVATE_SENTINEL","years_experience":3,"years_experience_is_lower_bound":True,
         "evidence":[{"id":"fact","verified":True,"claim":"Built Python APIs and SQL systems.","skills":["Python","APIs","SQL"]}]}


def job(key="one",**extra):
    return {"id":key,"company_id":"a","company":"Example A","title":"Backend Software Engineer","location":"New York, NY",
            "application_url":"https://jobs.ashbyhq.com/a/"+key,"canonical_url":"https://jobs.ashbyhq.com/a/"+key,
            "description":"Build Python APIs and SQL services. "*12+"\nRequirements: 3 years of engineering experience.",
            "requirements":["Python","SQL"],"provider":"ashby","source_url":"https://api.ashbyhq.com/posting-api/job-board/a",
            "mode":"LIVE","retrieved_at":NOW.isoformat(),"verification_status":"OPEN_VERIFIED","open_verified":True,
            "provenance":[],**extra}


class Employers:
    def __init__(self,records):self.records,self.calls,self.verifications=records,[],[]
    def watchlist(self,*args):return [{"id":x,"name":x,"ats":"ashby"} for x in self.records]
    def acquire(self,identity,**kwargs):
        self.calls.append(identity)
        if isinstance(self.records[identity],Exception):raise self.records[identity]
        return {"status":"COMPLETE","jobs":deepcopy(self.records[identity]),"counts":{"records_retrieved":len(self.records[identity])}}
    def verify(self,value):self.verifications.append(value["id"]);return value
    def is_verified(self,value,allow_closed=False):return value.get("verification_status")=="OPEN_VERIFIED" and value.get("open_verified") is True


class Domain:
    def __init__(self,path,employers):self.data_dir,self.discovery,self.saved=path,employers,{}
    def profile(self,identity):return deepcopy(PROFILE)
    def jobs(self):return list(self.saved.values())
    def job(self,identity):return self.saved[identity]
    def import_job(self,value):
        value=deepcopy(value);value["id"]="stored-"+value["id"].removeprefix("stored-");self.saved[value["id"]]=value;return value


def setup(tmp_path,records=None,simplify_jobs=None):
    employers=Employers(records or {"a":[job()]});domain=Domain(tmp_path,employers)
    simple=SimpleNamespace(fetch=lambda:{"status":"COMPLETE","jobs":simplify_jobs or [],"revision":"synthetic-revision"})
    old=V3DiscoveryService(domain,clock=lambda:NOW)
    service=AutonomousDiscoveryService(domain,employers,simple,old,clock=lambda:NOW)
    return service,AutonomousWorkflowEngine(service,mode="local"),employers


def test_autonomous_funnel_acquires_without_manual_selection_and_preserves_failed_company(tmp_path):
    service,engine,source=setup(tmp_path,{"a":[job(),job(),job("senior",description="Requires 8 years of experience.")],"b":RuntimeError("SECRET_ERROR")})
    batch=service.create_batch(include_existing=False)
    engine.start(batch)
    result=service.batch(batch["id"])
    assert result["status"]=="PARTIAL"
    assert result["counts"]["companies_succeeded"]==1 and result["counts"]["companies_blocked"]==1
    assert result["counts"]["duplicates_removed"]==1
    assert result["counts"]["automatically_shortlisted"]==1
    assert source.calls==["a","b"] and source.verifications==["one"]
    assert service.shortlist(batch["id"])[0]["shortlist_origin"]=="AUTOMATIC_DETERMINISTIC_RANKING"
    assert "SECRET_ERROR" not in json.dumps(result) and "PRIVATE_SENTINEL" not in json.dumps(result)


def test_completed_acquisition_reuses_artifact_after_service_restart(tmp_path):
    service,engine,source=setup(tmp_path)
    batch=service.create_batch(include_existing=False)
    engine.start(batch)
    uid=service._load("batches",batch["id"])["source_unit_ids"][0]
    before=len(source.calls)
    reloaded=AutonomousDiscoveryService(service.v2,source,service.simplify,service.legacy,clock=lambda:NOW)
    result=reloaded.run_activity(batch["id"],"source",uid)
    assert result["ok"] and len(source.calls)==before
    assert reloaded.attempts(batch["id"])[-1]["artifact_reused"]==1


def test_orchestrator_commands_and_envelopes_never_contain_candidate_or_provider_body(tmp_path):
    service,_,source=setup(tmp_path)
    batch=service.create_batch(include_existing=False)
    plan,value=autonomous_plan(),None
    while True:
        try:command=plan.send(value)
        except StopIteration:break
        value=service.run_activity(batch["id"],command["stage"],command["unit_id"])
        assert "PRIVATE_SENTINEL" not in json.dumps(value) and "description" not in value


def test_unknown_date_kept_and_eligibility_is_flagged_not_inferred():
    value=rank_opportunity(job(description=job()["description"]+" Must be authorized to work. Graduating in 2027."),PROFILE,NOW)
    assert value["freshness"]=="DATE_UNKNOWN" and value["shortlist_candidate"]
    assert value["requires_human_review"] and set(value["eligibility_flags"])>={"SPONSORSHIP_REVIEW","GRADUATION_REVIEW"}


def test_sparse_fresh_listing_gets_verification_but_not_unverified_recommendation(tmp_path):
    sparse=job("new",description="",requirements=[],provider="simplify_github",open_verified=False,verification_status="UNVERIFIED",posted_at=NOW.isoformat())
    service,engine,source=setup(tmp_path,{"a":[]},[sparse]);engine.start(service.create_batch(include_existing=False))
    assert source.verifications==["new"]
    assert service.batches()[0]["counts"]["automatically_shortlisted"]==0


def test_seniority_location_closed_filters_and_verification_bound(tmp_path):
    records=[job(str(i),posted_at=(NOW-timedelta(days=i)).isoformat()) for i in range(5)]
    records += [job("closed",active=False),job("london",location="London, UK"),job("lead",title="Principal Software Engineer")]
    service,engine,source=setup(tmp_path,{"a":records});engine.start(service.create_batch(include_existing=False,verify_limit=2))
    counts=service.batches()[0]["counts"]
    assert counts["closed_removed"]==1 and counts["unsuitable_filtered"]==2
    assert counts["verification_selected"]==2 and counts["verification_deferred"]==3
    assert source.verifications==["0","1"]


def test_interrupted_source_is_blocked_without_repeating_unknown_request(tmp_path):
    service,_,source=setup(tmp_path);batch=service.create_batch(include_existing=False)
    uid=service._load("batches",batch["id"])["source_unit_ids"][0]
    with service._db() as db:db.execute("INSERT INTO stages VALUES(?,?,?,?,?,?)",(batch["id"],"source",uid,"IN_FLIGHT",None,None))
    result=service.run_activity(batch["id"],"source",uid)
    assert result["error_code"]=="RETRIEVAL_OUTCOME_UNRESOLVED" and source.calls==[]


def test_cross_batch_unit_and_unbounded_inputs_rejected(tmp_path):
    service,_,_=setup(tmp_path);one=service.create_batch();two=service.create_batch()
    uid=service._load("batches",one["id"])["source_unit_ids"][0]
    with pytest.raises(ValueError):service.run_activity(two["id"],"source",uid)
    with pytest.raises(ValueError):service.create_batch(verify_limit=1000)
    with pytest.raises(ValueError):service.create_batch(["unconfigured"])
    with pytest.raises(ValueError):service.create_batch(per_company_limit=201)


def test_discovery_api_limit_matches_employer_adapter():
    from pydantic import ValidationError
    from careerflow.autonomous_api import DiscoveryRequest
    assert DiscoveryRequest(per_company_limit=200).per_company_limit==200
    with pytest.raises(ValidationError):DiscoveryRequest(per_company_limit=201)


@pytest.mark.parametrize("offset,expected,bonus", [(timedelta(days=30),"FUTURE_DATE_REVIEW",0), (timedelta(seconds=1),"FUTURE_DATE_REVIEW",0), (timedelta(hours=-24),"LAST_48_HOURS",8), (timedelta(hours=-60),"DAY_2",4)])
def test_posting_date_future_review_never_gets_freshness_boost(offset,expected,bonus):
    result=rank_opportunity(job(posted_at=(NOW+offset).isoformat()),PROFILE,NOW)
    assert result["freshness"]==expected
    assert result["ranking_score"]-result["score"]==bonus
    if offset.total_seconds()>0:
        assert result["requires_human_review"]
        assert "POSTING_DATE_REVIEW" in result["eligibility_flags"]


@pytest.mark.parametrize("location", ["Toronto, ON, CA", "Vancouver, BC, CA", "London, England (Hybrid)", "Aarhus, Denmark", "Remote - Europe", "Remote, Canada", "Bengaluru, India"])
def test_foreign_location_never_matches_us_state_abbreviation(location):
    result=rank_opportunity(job(location=location),PROFILE,NOW)
    assert result["location_fit"]=="OUTSIDE_US"
    assert not result["preliminary_candidate"] and not result["shortlist_candidate"]


@pytest.mark.parametrize("location", ["San Francisco, CA", "US-CA-Menlo Park", "New York, NY", "Remote, US"])
def test_explicit_us_locations_remain_candidates(location):
    result=rank_opportunity(job(location=location),PROFILE,NOW)
    assert result["location_fit"]=="US" and result["shortlist_candidate"]


def test_mixed_country_posting_preserves_explicit_us_option_with_review_flag():
    result=rank_opportunity(job(location="San Francisco, CA; Toronto, ON, CA"),PROFILE,NOW)
    assert result["location_fit"]=="US" and result["shortlist_candidate"]
    assert "US_OPTION_IN_MULTICOUNTRY_POSTING" in result["eligibility_flags"]
    assert result["requires_human_review"]


def test_structured_country_preferred_and_conflicts_not_assumed_us():
    canada=rank_opportunity(job(location="Remote",country_code="CA"),PROFILE,NOW)
    assert canada["location_fit"]=="OUTSIDE_US" and not canada["shortlist_candidate"]
    us=rank_opportunity(job(location="Remote",country="United States"),PROFILE,NOW)
    assert us["location_fit"]=="US" and us["shortlist_candidate"]
    conflict=rank_opportunity(job(location="Toronto, ON, CA",country="US"),PROFILE,NOW)
    assert conflict["location_fit"]=="UNKNOWN" and not conflict["shortlist_candidate"]
    assert "SOURCE_COUNTRY_LOCATION_CONFLICT" in conflict["eligibility_flags"]


@pytest.mark.parametrize("title,qualification,domain", [
    ("Hardware Integration Engineer", "4+ years of experience with autonomous hardware and software systems. Direct hands-on experience with LiDAR, RADAR, soldering and crimping.", "HARDWARE"),
    ("Software Engineer, Robotics Infrastructure", "You have prior experience at a robotics company and experience with ROS2 and Jetson.", "ROBOTICS"),
    ("Autonomy Platform Engineer", "Strong production C++ and Python experience. Experience with embedded Linux and robotics.", "EMBEDDED"),
    ("Software Engineer II, Android", "3+ years of industry Android application development experience.", "MOBILE"),
    ("Machine Learning Engineer", "2+ years of software engineering experience.", "MACHINE_LEARNING"),
])
def test_generic_python_evidence_does_not_qualify_specialist_practice(title,qualification,domain):
    record=job(title=title,description=job()["description"]+'\n'+qualification)
    result=rank_opportunity(record,PROFILE,NOW)
    assert result["requires_human_review"] and not result["shortlist_candidate"]
    assert domain in result["specialist_domain_review"]
    assert domain+'_EVIDENCE_REVIEW' in result["eligibility_flags"]
    assert rank_opportunity(record,PROFILE,NOW,preliminary=True)["preliminary_candidate"]


def test_verified_specific_domain_evidence_allows_reviewed_specialist_candidate():
    profile=deepcopy(PROFILE)
    profile["evidence"].append({"id":"mobile","verified":True,"claim":"Built Android applications using Kotlin.","skills":["Android","Kotlin"]})
    result=rank_opportunity(job(title="Software Engineer II, Android"),profile,NOW)
    assert result["shortlist_candidate"] and result["specialist_domain_review"]==[]
    profile["evidence"][-1]["verified"]=False
    assert not rank_opportunity(job(title="Software Engineer II, Android"),profile,NOW)["shortlist_candidate"]


def test_optional_robotics_and_generic_ai_native_title_do_not_create_false_gate():
    result=rank_opportunity(job(title="Software Engineer (AI-Native), Backend",description=job()["description"]+'\nNice to have experience includes:\nExperience with robotics middleware and embedded systems.'),PROFILE,NOW)
    assert result["shortlist_candidate"] and result["specialist_domain_review"]==[]
