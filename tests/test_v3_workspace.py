"""Public demonstration data never crosses from a private mutable record."""
import json
from types import SimpleNamespace

import pytest
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient

from careerflow.v3_api import router
from careerflow.v3_workspace import dashboard, demo_detail


class SyntheticService:
    def profile(self, identity):
        assert identity == "synthetic", "Demo must not request the private profile"
        return {"kind": "synthetic", "version": 1, "evidence": [{"verified": True}]}

    def runs(self):
        return [{"id": "public-run", "workflow_id": "cf-v2-public", "profile_id": "synthetic", "kind": "opportunity",
                 "job_id": "shared-job", "status": "NEEDS_REVIEW", "version": 1,
                 "stages": {"retrieve_jd": {"status": "COMPLETE", "result_ref": "public-jd"},
                            "tailor_resume": {"status": "COMPLETE", "result_ref": "synthetic-material"}}},
                {"id": "PRIVATE-RUN-MARKER", "profile_id": "private", "kind": "opportunity"}]

    def run(self, identity):
        return next(r for r in self.runs() if r["id"] == identity)

    def artifact(self, ref):
        if ref == "public-jd":
            return {"data": {"job": {"id": "shared-job", "title": "Backend Engineer", "company": "Example Employer",
                 "verification_status": "OPEN_VERIFIED", "provider": "ashby", "application_url": "https://jobs.ashbyhq.com/example/abc"}}}
        return {"data": {"rendered": {"pdf_status": "COMPILED", "pdf_path": "C:/PRIVATE-FILE-MARKER/private.pdf"}}}

    def job(self, identity):
        raise AssertionError("A demo must never read the mutable mailbox-enriched job")

    def run_detail(self, identity):
        raise AssertionError("The raw run API contains private enrichment and file paths")

    def mail_review(self):
        raise AssertionError("A demo must not read mail review records")


class PrivateDiscovery:
    def batches(self):
        raise AssertionError("A demo must not read private shortlist evidence")


def test_demo_projection_excludes_private_runs_mail_and_mutable_job():
    result = dashboard(SyntheticService(), PrivateDiscovery(), demo=True)
    assert len(result["opportunities"]) == 1
    assert result["opportunities"][0]["job"]["company"] == "Example Employer"
    assert result["mail_review"] == [] and result["watchlist"] == []
    assert "PRIVATE-" not in json.dumps(result)


def test_demo_detail_never_returns_filesystem_paths_or_private_runs():
    service, discovery = SyntheticService(), PrivateDiscovery()
    result = demo_detail(service, discovery, "public-run")
    assert result["artifacts"]["tailor_resume"]["data"]["rendered"]["pdf_path"] == "AVAILABLE"
    assert "PRIVATE-" not in json.dumps(result)
    with pytest.raises(KeyError):
        demo_detail(service, discovery, "PRIVATE-RUN-MARKER")


def test_demo_http_uses_the_allowlisted_projection():
    app = FastAPI()
    app.state.v2, app.state.v3_discovery = SyntheticService(), PrivateDiscovery()
    app.include_router(router)
    @app.exception_handler(KeyError)
    def missing(request: Request, exc):
        return JSONResponse({"detail": "Not found"}, status_code=404)
    with TestClient(app) as client:
        result = client.get("/api/v3/demo/runs/public-run")
        assert result.status_code == 200 and "PRIVATE-" not in result.text
        assert client.get("/api/v3/demo/runs/PRIVATE-RUN-MARKER").status_code == 404
        assert client.get("/api/v3/dashboard?mode=demo").json()["mode"] == "SYNTHETIC_DEMO"
        assert client.get("/api/v3/dashboard?mode=bad").status_code == 422
