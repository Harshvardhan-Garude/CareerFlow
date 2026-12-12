"""Loopback V2 dashboard API. Raw private values never enter workflow inputs."""
from pathlib import Path
import re
import uuid

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, PlainTextResponse

router = APIRouter(prefix="/api/v2")


def components(request):
    return request.app.state.v2, request.app.state.v2_engine


@router.get("/state")
def state(request: Request):
    service, engine = components(request)
    return {"jobs": service.jobs(), "runs": service.runs(), "profiles": service.profiles(),
            "watchlist": service.discovery.watchlist(), "demo_companies": service.discovery.demo_companies(),
            "mail_review": service.mail_review(),
            "hosted_research": service.discovery.hosted_research.status() if service.discovery.hosted_research else {"provider":"nasiko-hosted","configured":False},
            "llm": service.llm.status(), "workflow_mode": engine.mode,
            "submission": "MANUAL", "gmail": "READ_ONLY"}


@router.put("/watchlist")
def configure_company(request: Request, body: dict):
    return request.app.state.v2.discovery.configure_company(body)


@router.post("/mail/review/{event_id}")
def resolve_mail(request: Request, event_id: str, body: dict):
    service, engine = components(request)
    result = service.resolve_mail_review(event_id, body["run_id"])
    engine.flush_pending_mail_events()
    return result


@router.post("/profiles/ingest")
def ingest(request: Request):
    profile = request.app.state.resume_manager.ingest_private()
    return request.app.state.v2.upsert_profile(profile, kind="private")


@router.post("/profiles/{profile_id}/contacts")
def add_contact(request: Request, profile_id: str, body: dict):
    from .core import canonical
    if body.get("confirmed") is not True or not body.get("name") or not body.get("company"):
        raise HTTPException(422, "Confirm the supplied contact's name and company")
    values = {key: str(body.get(key, "")).strip() for key in ("name", "company", "role", "relationship", "email")}
    if any(len(value) > 500 for value in values.values()):
        raise HTTPException(422, "Contact fields must be at most 500 characters")
    service = request.app.state.v2
    profile = service.profile(profile_id)
    contact = {**values, "id": "contact-" + uuid.uuid4().hex, "company_id": canonical(values["company"]),
               "verified": True, "provenance": "USER_CONFIRMED"}
    profile["contacts"] = profile.get("contacts", []) + [contact]
    return service.upsert_profile(profile, kind=profile["kind"])


@router.post("/discovery")
def discovery(request: Request, body: dict):
    service, engine = components(request)
    allowed = {"source", "company_id", "limit", "preferences", "url", "description", "title", "company", "query"}
    if set(body) - allowed or body.get("source", "company") not in {"company", "startups", "mail_alerts", "manual", "nasiko"}:
        raise HTTPException(422, "Choose company, startups, mail_alerts, manual or nasiko discovery")
    if body.get("source") == "nasiko" and (not isinstance(body.get("query"), str) or not 1 <= len(body["query"]) <= 500):
        raise HTTPException(422, "Nasiko needs a public research query of at most 500 characters")
    if body.get("source", "company") == "company" and not body.get("company_id"):
        raise HTTPException(422, "Company source requires company_id")
    if not 1 <= int(body.get("limit", 3)) <= 5:
        raise HTTPException(422, "Discovery batches contain one to five opportunities")
    run = service.create_batch_run("discovery", body)
    workflow_id = engine.start(run, kind="discovery")
    return {"run": service.run(run["id"]), "workflow_id": workflow_id}


@router.post("/mailbox")
def mailbox(request: Request):
    service, engine = components(request)
    run = service.create_batch_run("mailbox")
    workflow_id = engine.start(run, kind="mailbox")
    return {"run": service.run(run["id"]), "workflow_id": workflow_id}


@router.post("/runs")
def start(request: Request, body: dict):
    service, engine = components(request)
    run = service.create_run(body["job_id"], body.get("profile_id", "synthetic"))
    workflow_id = engine.start(run, checkpoint_stage=body.get("demo_checkpoint_stage"))
    return {"run": service.run(run["id"]), "workflow_id": workflow_id}


@router.get("/runs/{run_id}")
def detail(request: Request, run_id: str):
    service, engine = components(request)
    result = service.run_detail(run_id)
    if result.get("job"):
        result["current_policy"] = service.policy(result["job"]["company_id"])
    return {**result, "workflow": engine.status(run_id)}


@router.get("/runs/{run_id}/consent")
def preview(request: Request, run_id: str):
    return request.app.state.v2.consent_preview(run_id)


@router.post("/runs/{run_id}/consent")
def consent(request: Request, run_id: str, body: dict):
    service, engine = components(request)
    if body.get("authorize") is not True:
        raise HTTPException(422, "Explicit authorization is required")
    engine.event(run_id, "private_consent", {"payload_hash":body["payload_hash"],"profile_version":body["profile_version"],"id":body.get("id") or uuid.uuid4().hex})
    return service.run(run_id)


@router.post("/runs/{run_id}/events")
def event(request: Request, run_id: str, body: dict):
    service, engine = components(request)
    payload = dict(body.get("payload", {}))
    payload.setdefault("id", payload.get("event_id") or payload.get("message_id") or uuid.uuid4().hex)
    result = engine.event(run_id, body["name"], payload)
    return {"accepted": True, "result": result, "run": service.run(run_id)}


@router.get("/runs/{run_id}/uncertainty")
def uncertainty(request: Request, run_id: str):
    return request.app.state.v2.uncertainty_preview(run_id)


@router.post("/runs/{run_id}/uncertainty")
def acknowledge_uncertainty(request: Request, run_id: str, body: dict):
    service, engine = components(request)
    result = service.review_uncertainty(run_id, body["version"], body["review_hash"], accepted=body.get("accepted") is True)
    engine.event(run_id, "resume", {"id": body.get("id") or uuid.uuid4().hex})
    return result


@router.post("/runs/{run_id}/arm-checkpoint")
def checkpoint(request: Request, run_id: str, body: dict):
    return request.app.state.v2_engine.arm_checkpoint(run_id, body["stage"])


@router.put("/runs/{run_id}/materials")
def edit(request: Request, run_id: str, body: dict):
    return request.app.state.v2.edit_materials(run_id, body)


@router.get("/runs/{run_id}/resume/{kind}")
def resume(request: Request, run_id: str, kind: str):
    service, _ = components(request)
    if kind not in {"tex", "pdf", "log"}:
        raise HTTPException(404, "Unknown artifact type")
    result = service.run_detail(run_id)["artifacts"].get("tailor_resume", {}).get("data", {}).get("rendered", {})
    selected = result.get({"tex": "tex_path", "pdf": "pdf_path", "log": "compile_log_path"}[kind])
    if not selected:
        raise HTTPException(404, "Artifact not available; inspect compilation status")
    storage_key = result.get("storage_key") or run_id
    if not isinstance(storage_key, str) or not re.fullmatch(r"[0-9a-f]{32}", storage_key):
        raise HTTPException(404, "Artifact not available")
    path, root = Path(selected).resolve(), (service.data_dir / "outputs" / storage_key).resolve()
    if root not in path.parents or not path.is_file():
        raise HTTPException(404, "Artifact not available")
    return FileResponse(path, filename="tailored-resume." + kind, media_type="application/pdf" if kind == "pdf" else "text/plain")


@router.post("/demo/fixtures")
def fixtures(request: Request):
    if not request.app.state.cfg.demo:
        raise HTTPException(403, "Synthetic recovery fixtures require demo mode")
    from .fixtures import build_fixtures
    service, _ = components(request)
    data = build_fixtures(service.clock())
    for policy in data["policies"]:
        if policy["company_id"] in {"relay", "seedling"}:
            if policy["company_id"] == "relay":
                policy.update(referral_before_apply=True,
                              excerpt="Synthetic recovery fixture: a confirmed employee referral is required before applying. No application quota is imposed.")
            service.save_policy(policy["company_id"], policy)
    jobs = []
    for job in data["jobs"]:
        if job["company_id"] in {"relay", "seedling"}:
            job.update(verification_status="FIXTURE", requirements_classified=True)
            jobs.append(service.import_job(job))
    return {"mode": "FIXTURE", "jobs": jobs, "job_id": next(j["id"] for j in jobs if j["company_id"] == "relay")}


@router.post("/mail/events")
def synthetic_mail(request: Request, body: dict):
    if not request.app.state.cfg.demo or any(e.get("mode") != "FIXTURE" for e in body.get("events", [])):
        raise HTTPException(403, "This endpoint accepts explicitly synthetic demo events only")
    result = request.app.state.v2.record_mail_events(body.get("events", []))
    request.app.state.v2_engine.flush_pending_mail_events()
    if request.app.state.v2_engine.mode == "local":
        request.app.state.v2_engine.tick()
    return result
