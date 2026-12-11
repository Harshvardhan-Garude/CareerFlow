"""Loopback-only demonstration API. Application effects always target the sandbox."""
from contextlib import asynccontextmanager
import asyncio
import os
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware
from pydantic import BaseModel, Field
import httpx

from .config import Settings


class Event(BaseModel):
    name: str
    payload: dict[str, Any] = Field(default_factory=dict)


class Discovery(BaseModel):
    provider: str = "fixture"
    board_token: str | None = None


class Draft(BaseModel):
    resume_text: str = Field(max_length=100000)


def create_app(settings: Settings | None = None):
    @asynccontextmanager
    async def lifespan(app):
        from .core import Service
        from .memory import GraphMemory
        from .workflows import WorkflowEngine
        cfg = settings or Settings.from_env()
        cfg.data_dir.mkdir(parents=True, exist_ok=True)
        memory = GraphMemory(cfg.data_dir / "memory.rl", mode=cfg.memory_mode)
        service = Service(cfg.data_dir, memory=memory)
        service.seed()
        engine = WorkflowEngine(service, mode=cfg.workflow_mode,
                                referral_seconds=cfg.referral_seconds,
                                followup_seconds=cfg.followup_seconds, demo=cfg.demo)
        app.state.cfg, app.state.service, app.state.engine, app.state.memory = cfg, service, engine, memory
        await asyncio.to_thread(engine.start_worker)
        async def local_clock():
            while True:
                try:
                    await asyncio.to_thread(engine.tick)
                except Exception:
                    import logging
                    logging.getLogger("careerflow").exception("Local simulator tick failed")
                await asyncio.sleep(1)
        task = asyncio.create_task(local_clock()) if cfg.workflow_mode == "local" else None
        try:
            yield
        finally:
            if task:
                task.cancel()
                try:
                    await task
                except asyncio.CancelledError:
                    pass
            await asyncio.to_thread(engine.stop_worker)
            memory.close()

    app = FastAPI(title="CareerFlow sandbox", version="0.1.0", lifespan=lifespan)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost", "testserver"])

    @app.middleware("http")
    async def protect_mutations(request: Request, call_next):
        if request.method in {"POST", "PUT", "PATCH", "DELETE"} and request.url.path.startswith("/api/"):
            if request.headers.get("x-careerflow") != "1":
                return JSONResponse({"detail": "Send X-CareerFlow: 1 for local API writes"}, status_code=403)
            origin = request.headers.get("origin")
            if origin and origin not in {"http://127.0.0.1:8010", "http://localhost:8010", str(request.base_url).rstrip("/")}:
                return JSONResponse({"detail": "Cross-origin writes are disabled"}, status_code=403)
        return await call_next(request)

    @app.exception_handler(ValueError)
    async def invalid_operation(request, exc):
        return JSONResponse({"detail": str(exc)}, status_code=409)

    @app.exception_handler(KeyError)
    async def not_found(request, exc):
        return JSONResponse({"detail": "Record not found"}, status_code=404)

    @app.exception_handler(httpx.HTTPError)
    async def provider_failed(request, exc):
        return JSONResponse({"detail": "The selected live provider is unavailable. No fixture fallback was used."}, status_code=502)

    @app.get("/api/health")
    def health():
        return {"status": "ok", "pid": os.getpid(), "workflow_mode": app.state.cfg.workflow_mode}

    @app.get("/api/integrations")
    def integrations():
        cfg = app.state.cfg
        return {"diagrid": {"mode": "LIVE" if cfg.workflow_mode == "diagrid" else "LOCAL",
                            "description": "Diagrid durable workflows" if cfg.workflow_mode == "diagrid" else "Persisted local simulator; not Diagrid"},
                "memory": {"mode": "LOCAL", "provider": cfg.memory_mode, "stats": app.state.memory.stats()},
                "reasoning": {"mode": "LOCAL", "provider": "LangGraph deterministic evidence scoring", "token_usage": None},
                "nasiko": {"mode": "UNAVAILABLE",
                           "router_configured": all(os.getenv(k) for k in ("OPENAI_BASE_URL", "OPENAI_API_KEY", "OPENAI_MODEL")),
                           "gateway_configured": all(os.getenv(k) for k in ("MCP_GATEWAY_URL", "MCP_GATEWAY_TOKEN")),
                           "description": "Optional routing adapter; no hosted deployment or trace verified"},
                "submission": {"mode": "SANDBOX", "description": "Independent persistent portal receipts; no real applications"},
                "discovery": {"mode": "FIXTURE", "live_provider": "Greenhouse public GET job board, on demand"},
                "demo": cfg.demo, "referral_seconds": cfg.referral_seconds, "followup_seconds": cfg.followup_seconds,
                "crash_enabled": cfg.demo and os.getenv("CAREERFLOW_ALLOW_CRASH") == "1"}

    @app.get("/api/profile")
    def profile():
        return app.state.service.profile()

    @app.put("/api/profile")
    def profile_save(body: dict):
        return app.state.service.save_profile(body)

    @app.post("/api/seed")
    def seed():
        app.state.service.seed()
        return {"status": "Synthetic fixtures loaded without resetting existing records"}

    @app.post("/api/discover")
    def discover(body: Discovery):
        service = app.state.service
        if body.provider == "fixture":
            result = service.discover_fixture()
        elif body.provider == "greenhouse" and body.board_token:
            from .providers import GreenhouseProvider
            jobs = GreenhouseProvider().discover(body.board_token, service.profile().get("preferences"))
            result = service.import_jobs(jobs)
        else:
            raise HTTPException(422, "Use fixture or greenhouse with an employer board token")
        return {"result": result, "opportunities": service.opportunities()}

    @app.get("/api/opportunities")
    def opportunities():
        return app.state.service.opportunities()

    @app.get("/api/jobs/{job_id}")
    def job_detail(job_id: str):
        return app.state.service.detail(job_id)

    @app.post("/api/jobs/{job_id}/start")
    def start(job_id: str):
        application = app.state.service.create_application(job_id)
        workflow_id = app.state.engine.start(application)
        return {"application": app.state.service.get_application(application["id"]), "workflow_id": workflow_id}

    @app.post("/api/policies/{company_id}/research")
    def research(company_id: str, mode: str = "live"):
        from .providers import PolicyResearch
        policy = PolicyResearch(app.state.cfg.data_dir).research(company_id, mode=mode, force=True)
        return app.state.service.save_policy(company_id, policy)

    @app.get("/api/applications/{app_id}")
    def application(app_id: str):
        return app.state.service.get_application(app_id)

    @app.get("/api/applications/{app_id}/timeline")
    def timeline(app_id: str):
        return {"events": app.state.service.timeline(app_id), "workflow": app.state.engine.status(app_id)}

    @app.post("/api/applications/{app_id}/events")
    def send_event(app_id: str, event: Event):
        if event.name not in {"approval", "referral_sent", "referral", "response"}:
            raise HTTPException(422, "Unsupported normalized event type")
        if event.name == "approval" and (type(event.payload.get("version")) is not int or type(event.payload.get("approved")) is not bool):
            raise HTTPException(422, "Approval requires integer version and boolean approved")
        if event.name == "response":
            if "type" not in event.payload and "status" in event.payload:
                event.payload["type"] = {"INTERVIEWING": "interview", "REJECTED": "rejection", "OFFER": "offer", "APPLIED": "reply"}.get(event.payload["status"])
            if event.payload.get("type", "reply") not in {"interview", "interviewing", "rejection", "rejected", "offer", "reply"}:
                raise HTTPException(422, "Response type must be interview, rejection, offer or reply")
        result = app.state.engine.event(app_id, event.name, event.payload)
        return {"accepted": True, "result": result}

    @app.post("/api/applications/{app_id}/regenerate")
    def regenerate(app_id: str):
        application = app.state.service.get_application(app_id)
        if application["state"] != "AWAITING_APPROVAL":
            raise HTTPException(409, "Regenerate materials while awaiting approval")
        return app.state.service.prepare(app_id)

    @app.post("/api/applications/{app_id}/reconsider")
    def reconsider(app_id: str):
        return {"workflow_id": app.state.engine.reconsider(app_id), "application": app.state.service.get_application(app_id)}

    @app.post("/api/applications/{app_id}/reconcile")
    def reconcile(app_id: str):
        return app.state.service.reconcile(app_id)

    @app.put("/api/applications/{app_id}/draft")
    def edit_draft(app_id: str, body: Draft):
        return app.state.service.edit_draft(app_id, body.resume_text)

    @app.get("/api/applications/{app_id}/resume", response_class=PlainTextResponse)
    def resume(app_id: str):
        application = app.state.service.get_application(app_id)
        return PlainTextResponse(application.get("resume_markdown", ""), headers={"Content-Disposition": 'attachment; filename="tailored-resume.md"'})

    @app.post("/api/applications/{app_id}/arm-crash")
    def arm_crash(app_id: str):
        cfg = app.state.cfg
        if not cfg.demo or os.getenv("CAREERFLOW_ALLOW_CRASH") != "1":
            raise HTTPException(403, "Controlled failure requires demo mode and CAREERFLOW_ALLOW_CRASH=1")
        application = app.state.service.get_application(app_id)
        if application["state"] in {"APPLIED", "SUBMITTING", "INTERVIEWING", "REJECTED", "OFFER", "CLOSED"}:
            raise HTTPException(409, "Arm the failure before submitting")
        return app.state.service.set_state(app_id, application["state"], crash_after_submit=True)

    static = Path(__file__).parent / "static"
    app.mount("/static", StaticFiles(directory=static), name="static")

    @app.get("/", include_in_schema=False)
    def dashboard():
        return FileResponse(static / "index.html")

    return app


app = create_app()
