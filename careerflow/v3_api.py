"""V3 daily discovery endpoints. V1/V2 workflow and consent APIs are retained."""
from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field
from pathlib import Path
import json
import re

from .v3_workspace import dashboard, demo_detail
from .evidence_selection import SELECTION_VERSION
from .storage import digest

router = APIRouter(prefix="/api/v3")


@router.get("/career-map")
def graph_view(request: Request, response: Response, mode: str = "redacted"):
    response.headers["Cache-Control"] = "no-store"
    if mode not in {"private", "redacted", "demo"}:
        raise HTTPException(422, "Choose private, redacted or demo", headers={"Cache-Control":"no-store"})
    from .career_map import career_map
    try:
        return career_map(request.app.state.v2, getattr(request.app.state,"referrals",None), mode=mode)
    except Exception:
        raise HTTPException(409, "The requested local graph is not available", headers={"Cache-Control":"no-store"}) from None


class DiscoveryRequest(BaseModel):
    company_ids: list[str] = Field(min_length=1, max_length=12)
    profile_id: str = "private"
    per_company_limit: int = Field(default=20, ge=1, le=30)
    shortlist_limit: int = Field(default=10, ge=1, le=10)


class ProfilePreferences(BaseModel):
    years_experience_minimum: float = Field(ge=0, le=60)
    relocation: bool
    work_arrangements: list[str]


@router.put("/profile/preferences")
def stated_preferences(request: Request, body: ProfilePreferences):
    if not set(body.work_arrangements) <= {"onsite", "hybrid", "remote"}:
        raise HTTPException(422, "Choose onsite, hybrid or remote")
    service = request.app.state.v2
    profile = service.profile("private")
    profile.update(years_experience=body.years_experience_minimum, years_experience_is_lower_bound=True,
                   experience_source="USER_STATED", experience_verified_independently=False)
    profile["preferences"] = {**profile.get("preferences", {}), "locations": ["United States"],
                              "relocation": body.relocation, "work_arrangements": body.work_arrangements}
    result = service.upsert_profile(profile, kind="private")
    return {"profile_id": result["id"], "version": result["version"], "source": "USER_STATED",
            "private_transmission_authorized": False}


@router.get("/dashboard")
def daily(request: Request, mode: str = "private"):
    if mode not in {"private", "demo"}:
        raise HTTPException(422, "Choose private or demo")
    discovery = request.app.state.v3_discovery
    if mode == "private" and hasattr(request.app.state, "autonomous") and request.app.state.autonomous.batches():
        discovery = request.app.state.autonomous
    result = dashboard(request.app.state.v2, discovery, demo=mode == "demo")
    if mode == "private" and hasattr(request.app.state, "v3_mail"):
        result["mail_review_v3"] = request.app.state.v3_mail.review_items()
        if hasattr(request.app.state, "career_history"):
            for item in result["mail_review_v3"]:
                try:
                    item["history_suggestions"] = request.app.state.career_history.suggestions(item["receipt_id"]).get("suggestions", [])
                    item["history_suggestions_status"] = "REVIEW_REQUIRED"
                except Exception:
                    # A missing/invalid local receipt must not break the daily
                    # screen or expose exception text from private records.
                    item["history_suggestions"] = []
                    item["history_suggestions_status"] = "LOCAL_MATCHING_UNAVAILABLE"
        result["application_history"] = request.app.state.v3_mail.history()
        result["mail_batches"] = request.app.state.v3_mail.batches()
    if mode == "private" and hasattr(request.app.state, "v3_schedule"):
        result["schedule"] = request.app.state.v3_schedule.get_config()
    if mode == "private" and hasattr(request.app.state, "v3_sources"):
        result["source_coverage"] = request.app.state.v3_sources.coverage()
    if mode == "private" and hasattr(request.app.state, "employers"):
        result["employer_coverage"] = request.app.state.employers.coverage()
        result["hunter"] = request.app.state.hunter.status()
        result["referrals"] = request.app.state.referrals.runs("private")
        result["confirmed_history"] = request.app.state.career_history.confirmed()
    return result


@router.get("/schedule")
def daily_config(request: Request):
    return request.app.state.v3_schedule.get_config()


@router.put("/schedule")
def save_daily_config(request: Request, body: dict):
    return request.app.state.v3_schedule.save_config(body)


@router.post("/schedule/budget-approval")
def approve_daily_budget(request: Request, body: dict):
    return request.app.state.v3_schedule.approve_budget(body.get("config_digest"), confirmed=body.get("confirmed") is True)


@router.post("/schedule/enabled")
def enable_daily(request: Request, body: dict):
    service = request.app.state.v3_schedule
    result = service.set_enabled(body.get("enabled"), body.get("config_digest"), confirmed=body.get("confirmed") is True)
    if result["schedule_enabled"]:
        try:
            result["workflow_id"] = request.app.state.v3_schedule_engine.start()
        except Exception:
            service.set_enabled(False)
            raise HTTPException(503, "Schedule activation failed; execution remains disabled") from None
    return result


@router.post("/mailbox")
def incremental_mailbox(request: Request, body: dict):
    service, engine = request.app.state.v3_mail, request.app.state.v3_mail_engine
    purpose = body.get("purpose", "application_responses")
    batch = service.create_batch(purpose=purpose, profile_id="private", days=7)
    workflow_id = engine.start(batch)
    return {"batch": service.batch(batch["id"]), "workflow_id": workflow_id}


@router.get("/mailbox/{batch_id}")
def mailbox_detail(request: Request, batch_id: str):
    return {"batch": request.app.state.v3_mail.batch(batch_id), "workflow": request.app.state.v3_mail_engine.status(batch_id)}


@router.post("/mailbox/review/{receipt_id}")
def review_mailbox(request: Request, receipt_id: str, body: dict):
    if body.get("dismiss") is True:
        return request.app.state.v3_mail.dismiss_review(receipt_id, confirmed=body.get("confirmed") is True)
    return request.app.state.v3_mail.resolve_review(receipt_id, body.get("run_id"), confirmed=body.get("confirmed") is True)


@router.post("/research/import")
def research_import(request: Request):
    return request.app.state.v3_research.import_manifest()


@router.get("/research/{company_id}")
def research_context(request: Request, company_id: str):
    return request.app.state.v3_research.company_context(company_id)


@router.get("/outreach/{job_id}")
def outreach_drafts(request: Request, job_id: str):
    return request.app.state.v3_research.drafts(job_id, profile_id="private")


@router.post("/outreach/{job_id}")
def create_local_draft(request: Request, job_id: str, body: dict):
    return request.app.state.v3_research.draft(job_id, profile_id="private", kind=body.get("kind", "linkedin"), contact_id=body.get("contact_id"))


@router.get("/demo/runs/{run_id}")
def synthetic_detail(request: Request, run_id: str):
    return demo_detail(request.app.state.v2, request.app.state.v3_discovery, run_id)


def opportunity_preview(service, job_id):
    """Local graph projection only: no workflow, research or model execution."""
    with service._lock:
        profile, job = service.profile("private"), service.job(job_id)
        selected = service._select_evidence(profile, job)
        packet = service._packet_for(profile, job, run={"evidence_selection_version": SELECTION_VERSION}, selected=selected)
        return {"job_id": job_id, "profile_version": profile["version"], "payload_hash": digest(packet),
                "preview": packet, "selection": selected["selection"], "requires_consent": True,
                "scope": "Only the displayed minimized evidence and public job may be sent to the official OpenAI API for fit, strategy, materials and outreach. Public policy and prior model results may be added as context. No contacts, raw resume, source paths or mailbox contents.",
                "workflow_started": False, "model_calls": 0}


@router.get("/opportunities/{job_id}/consent")
def before_run_preview(request: Request, job_id: str):
    return opportunity_preview(request.app.state.v2, job_id)


@router.post("/opportunities/{job_id}/prepare")
def approved_preparation(request: Request, job_id: str, body: dict):
    if body.get("authorize") is not True:
        raise HTTPException(422, "Approve the exact evidence preview before starting preparation")
    if type(body.get("profile_version")) is not int or not isinstance(body.get("payload_hash"), str) or not re.fullmatch(r"[0-9a-f]{64}", body["payload_hash"]):
        raise HTTPException(422, "Supply the exact integer profile version and packet hash from the preview")
    service, engine = request.app.state.v2, request.app.state.v2_engine
    with service._lock:
        preview = opportunity_preview(service, job_id)
        if body.get("payload_hash") != preview["payload_hash"] or body.get("profile_version") != preview["profile_version"]:
            raise HTTPException(409, "The evidence or job changed. Review the current packet before creating a run.")
        run = service.create_run(job_id, "private")
        # Legacy already-existing runs keep their original packet algorithm.
        current = service.consent_preview(run["id"])
        if current["payload_hash"] != preview["payload_hash"]:
            raise HTTPException(409, "This existing run uses its preserved earlier packet. Review it through the run consent screen.")
        service.grant_consent(run["id"], preview["payload_hash"], preview["profile_version"])
    workflow_id = engine.start(service.run(run["id"]))
    return {"run": service.run(run["id"]), "workflow_id": workflow_id}


@router.post("/discovery")
def discover(request: Request, body: DiscoveryRequest):
    service, engine = request.app.state.v3_discovery, request.app.state.v3_engine
    batch = service.create_batch(**body.model_dump())
    workflow_id = engine.start(batch)
    return {"batch": service.batch(batch["id"]), "workflow_id": workflow_id}


@router.post("/discovery/import")
def import_captured(request: Request, body: dict):
    root = (Path(__file__).resolve().parents[1] / ".local/v3/discovery").resolve()
    source = Path(body.get("path", "")).resolve()
    if root not in source.parents or source.suffix != ".json" or not source.is_file() or source.stat().st_size > 20_000_000:
        raise HTTPException(422, "Choose an existing bounded public discovery manifest under .local/v3/discovery")
    manifest = json.loads(source.read_text(encoding="utf-8-sig"))
    service, engine = request.app.state.v3_discovery, request.app.state.v3_engine
    batch = service.import_verified_batch(manifest, profile_id="private", shortlist_limit=10, source_manifest=source)
    workflow_id = engine.start(batch)
    return {"batch": service.batch(batch["id"]), "workflow_id": workflow_id}


@router.get("/discovery/{batch_id}")
def discovery_detail(request: Request, batch_id: str):
    return {"batch": request.app.state.v3_discovery.batch(batch_id),
            "workflow": request.app.state.v3_engine.status(batch_id)}


@router.get("/discovery/{batch_id}/shortlist")
def shortlist(request: Request, batch_id: str):
    return request.app.state.v3_discovery.shortlist(batch_id)
