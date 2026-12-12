"""Manual triggers for autonomous discovery, relationship review and referrals."""
from fastapi import APIRouter, Request, HTTPException
from pydantic import BaseModel, Field
from uuid import uuid4
import re

router=APIRouter(prefix="/api/career")


class DiscoveryRequest(BaseModel):
    company_ids:list[str]|None=Field(default=None,max_length=30)
    include_simplify:bool=True
    include_existing:bool=True
    verify_limit:int=Field(default=30,ge=1,le=50)
    shortlist_limit:int=Field(default=10,ge=1,le=10)
    per_company_limit:int=Field(default=200,ge=1,le=200)


@router.post("/discovery")
def discover(request:Request,body:DiscoveryRequest):
    service=request.app.state.autonomous
    batch=service.create_batch(**body.model_dump())
    workflow_id=request.app.state.autonomous_engine.start(batch)
    return {"batch":service.batch(batch["id"]),"workflow_id":workflow_id}


@router.get("/discovery/{batch_id}")
def batch(request:Request,batch_id:str):
    return {"batch":request.app.state.autonomous.batch(batch_id),"workflow":request.app.state.autonomous_engine.status(batch_id)}


@router.get("/coverage")
def coverage(request:Request):
    return request.app.state.employers.coverage()


@router.post("/discovery/{batch_id}/rerank")
def rerank(request:Request,batch_id:str):
    service=request.app.state.autonomous
    value=service.create_rerank(batch_id)
    workflow_id=request.app.state.autonomous_engine.start(value)
    return {"batch":value,"workflow_id":workflow_id}


@router.get("/hunter")
def hunter_status(request:Request):
    return request.app.state.hunter.status()


@router.post("/hunter/account")
def hunter_account(request:Request):
    return request.app.state.hunter.check_account()


@router.get("/contacts/{job_id}")
def contacts(request:Request,job_id:str):
    return request.app.state.referrals.rank_contacts(job_id)


@router.post("/contacts/{contact_id}/email")
def find_professional_email(request:Request,contact_id:str,body:dict):
    if body.get("confirmed") is not True:
        raise HTTPException(422,"Explicitly request this targeted professional lookup")
    service=request.app.state.referrals
    contact=service.contact(contact_id)
    result=request.app.state.hunter.find_email(contact,run_id="manual-"+contact_id)
    service.attach_hunter_result(contact_id,result)
    return result


@router.post("/relationships/linkedin")
def linkedin_csv(request:Request,body:dict):
    result=request.app.state.relationships.import_linkedin_csv(body.get("csv_text"))
    projection=sync_relationship_projection(request)
    return {**{k:v for k,v in result.items() if k!="contacts"},"projection":projection}


def sync_relationship_projection(request):
    source,target=request.app.state.relationships,request.app.state.referrals
    projected=set()
    counts={"contacts_projected":0,"contacts_skipped_incomplete":0,"interactions_projected":0,"interactions_skipped_unprojected_contact":0}
    for contact in source.contacts():
        # Official exports can omit a current employer or role. Keep those
        # source rows locally, but do not invent facts to satisfy graph inputs.
        if any(not isinstance(contact.get(field),str) or not contact[field].strip() or len(contact[field])>200
               for field in ("id","name","company_id","role")):
            counts["contacts_skipped_incomplete"]+=1
            continue
        target.upsert_contact(contact)
        projected.add(contact["id"])
        counts["contacts_projected"]+=1
    for interaction in source.interactions():
        if interaction.get("contact_id") in projected:
            target.add_interaction(interaction["contact_id"],interaction)
            counts["interactions_projected"]+=1
        else:
            counts["interactions_skipped_unprojected_contact"]+=1
    return counts


@router.post("/relationships/history-preview")
def professional_scope(request:Request,body:dict):
    return request.app.state.relationships.scope(body.get("company_id"),body.get("employer_domain"),days=body.get("days",30),max_messages=body.get("max_messages",5))


@router.post("/relationships/history")
def professional_history(request:Request,body:dict):
    source=request.app.state.relationships
    source.approve_scope(body.get("scope",{}),confirmed=body.get("confirmed") is True)
    result=source.sync_professional_history(body["scope"]["scope_key"])
    return {**result,"projection":sync_relationship_projection(request)}


@router.get("/history")
def confirmed_history(request:Request):
    return {"confirmed":request.app.state.career_history.confirmed(),"history_complete":False}


@router.post("/history")
def confirm_historical_application(request:Request,body:dict):
    return request.app.state.career_history.confirm(body)


@router.get("/history/suggestions/{receipt_id}")
def history_suggestions(request:Request,receipt_id:str):
    return request.app.state.career_history.suggestions(receipt_id)


@router.get("/referrals")
def referrals(request:Request):
    return request.app.state.referrals.runs("private")


@router.post("/referrals")
def start_referral(request:Request,body:dict):
    service=request.app.state.referrals
    # Public UI cannot mark a private lifecycle as simulated or shorten its wait.
    run=service.create(body["job_id"],profile_id="private",contact_id=body["contact_id"],
                       preparation_run_id=body.get("preparation_run_id"),wait_hours=body.get("wait_hours",48))
    workflow_id=request.app.state.referral_engine.start(run)
    return {"run":service.run(run["id"]),"workflow_id":workflow_id}


@router.get("/referrals/{run_id}")
def referral_detail(request:Request,run_id:str):
    if request.app.state.referrals.run(run_id).get("profile_id")!="private":
        raise HTTPException(404,"Private referral not found")
    return {"detail":request.app.state.referrals.detail(run_id),"workflow":request.app.state.referral_engine.status(run_id)}


@router.post("/referrals/{run_id}/events")
def referral_event(request:Request,run_id:str,body:dict):
    service=request.app.state.referrals
    if service.run(run_id).get("profile_id")!="private":
        raise HTTPException(404,"Private referral not found")
    payload=dict(body.get("payload") or {})
    payload.setdefault("id",uuid4().hex)
    result=request.app.state.referral_engine.event(run_id,body["name"],payload)
    return {"result":result,"run":service.run(run_id)}


def _demo_allowed(request):
    if not request.app.state.cfg.demo:
        raise HTTPException(403,"Synthetic verification is disabled")


def _demo_run(request,run_id):
    _demo_allowed(request)
    value=request.app.state.referrals.run(run_id)
    if value.get("profile_id")!="synthetic" or value.get("synthetic") is not True:
        raise HTTPException(404,"Synthetic lifecycle not found")
    return value


@router.post("/demo/referrals")
def create_demo_referral(request:Request,body:dict):
    _demo_allowed(request)
    if body.get("confirmed_synthetic") is not True:
        raise HTTPException(422,"Explicitly confirm this simulated lifecycle")
    from .referral_demo import create_referral_demo
    run=create_referral_demo(request.app.state.referrals,body.get("case"),job_id=body.get("job_id"),
        contact_id=body.get("contact_id"),wait_seconds=body.get("wait_seconds",120),
        followup_seconds=body.get("followup_seconds",120))
    request.app.state.referral_engine.start(run)
    return demo_referral(request,run["id"])


@router.get("/demo/referrals/{run_id}")
def demo_referral(request:Request,run_id:str):
    run=_demo_run(request,run_id)
    detail=request.app.state.referrals.detail(run_id)
    # A synthetic candidate may reference an actual contact. Only identifiers,
    # hashes and aggregate lifecycle proof may leave this projection.
    fields=("id","workflow_id","status","version","synthetic","communication_mode","deadline","deadline_kind",
            "stage_refs","draft_hash","referral_status","followup_status","error_code","outreach_sent_at","applied_at")
    hunter=detail["artifacts"].get("hunter",{})
    return {"run":{k:run.get(k) for k in fields},"attempts":detail["attempts"],"event_counts":detail["event_counts"],
            "hunter_committed":bool(hunter.get("result_id")),"hunter_status":hunter.get("verification_status",hunter.get("status")),
            "workflow":request.app.state.referral_engine.status(run_id),"sending_enabled":False,
            "label":"SIMULATED COMMUNICATIONS — real durable runtime"}


@router.post("/demo/referrals/{run_id}/events")
def demo_referral_event(request:Request,run_id:str,body:dict):
    _demo_run(request,run_id)
    if body.get("name") not in {"draft_reviewed","outreach_sent","referral_response","application_confirmed","response","close"}:
        raise HTTPException(422,"Choose a supported simulated event")
    payload={k:v for k,v in (body.get("payload") or {}).items() if k in {"id","confirmed","version","draft_hash","channel","outcome"}}
    payload["simulated"]=True
    payload.setdefault("id",uuid4().hex)
    if not re.fullmatch(r"[A-Za-z0-9_.:-]{1,180}",str(payload["id"])):
        raise HTTPException(422,"Use an opaque synthetic event identifier")
    request.app.state.referral_engine.event(run_id,body["name"],payload)
    return demo_referral(request,run_id)
