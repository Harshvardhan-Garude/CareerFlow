"""New availability evidence must outrank historical shortlist optimism."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from careerflow.v3_discovery import V3DiscoveryService
from careerflow.v3_workspace import dashboard


NOW = datetime(2026, 12, 11, tzinfo=timezone.utc)


def posting(**changes):
    return {"id": "job-one", "company_id": "example", "company": "Example", "title": "Backend Engineer",
            "application_url": "https://jobs.ashbyhq.com/example/one", "description": "Build production Python APIs. " * 20,
            "provider": "ashby", "source_url": "https://api.ashbyhq.com/posting-api/job-board/example",
            "retrieved_at": NOW.isoformat(), "verification_status": "OPEN_VERIFIED", "open_verified": True,
            "mode": "LIVE", "active": True, "provenance": [], **changes}


class Domain:
    def __init__(self, row):
        self.row = row
        self.discovery = SimpleNamespace(watchlist=lambda *_: [{"id": "example", "name": "Example", "careers_url": "https://example.com/careers"}])
    def jobs(self): return [deepcopy(self.row)]
    def job(self, identity): return deepcopy(self.row)
    def import_job(self, row): self.row = deepcopy(row); return self.row
    def profile(self, identity): return {"id": "private", "kind": "private", "version": 1, "evidence": []}
    def runs(self): return []
    def mail_review(self): return []
    def policy(self, company): return {"status": "UNKNOWN"}


def service(row):
    domain = Domain(row)
    discovery = V3DiscoveryService.__new__(V3DiscoveryService)
    discovery.v2, discovery.source, discovery.clock = domain, domain.discovery, lambda: NOW
    discovery.batches = lambda: [{"id": "empty-new", "profile_id": "private", "created_at": "2026-12-11T01:00:00Z"},
                                 {"id": "historical", "profile_id": "private", "created_at": "2026-12-10T01:00:00Z"}]
    discovery.shortlist = lambda identity: [] if identity == "empty-new" else [{"job_id": "job-one", "job": posting(), "score": 90}]
    return discovery, domain


def test_official_closure_replaces_open_record_and_hides_historical_card():
    discovery, domain = service(posting())
    closed = posting(verification_status="CLOSED", open_verified=False, active=False, description="")
    result = discovery._import_strongest(closed)
    assert result["verification_status"] == "CLOSED" and not result["open_verified"] and not result["active"]
    assert result["description"] == posting()["description"]
    assert dashboard(domain, discovery)["opportunities"] == []


def test_weak_mail_closed_claim_cannot_replace_official_availability():
    discovery, domain = service(posting())
    incoming = posting(provider="linkedin_alert", source_url="https://www.linkedin.com/jobs/view/one", verification_status="CLOSED", open_verified=False)
    assert discovery._import_strongest(incoming)["verification_status"] == "OPEN_VERIFIED"
    assert len(dashboard(domain, discovery)["opportunities"]) == 1


def test_weak_hit_cannot_reopen_closed_record_but_new_official_open_capture_can():
    discovery, domain = service(posting(verification_status="CLOSED", open_verified=False, active=False))
    weak = posting(provider="startup_search", verification_status="UNVERIFIED", open_verified=False)
    assert discovery._import_strongest(weak)["verification_status"] == "CLOSED"
    assert discovery._import_strongest(posting())["verification_status"] == "OPEN_VERIFIED"


@pytest.mark.parametrize("fields", [{"retrieved_at": (NOW - timedelta(days=3)).isoformat()},
                                     {"deadline": (NOW - timedelta(seconds=1)).isoformat()},
                                     {"active": False}, {"verification_status": "CLOSED", "open_verified": False}])
def test_old_shortlist_is_not_shown_when_current_job_is_stale_expired_or_closed(fields):
    discovery, domain = service(posting(**fields))
    assert not discovery._is_verified(domain.row)
    assert dashboard(domain, discovery)["opportunities"] == []


def test_empty_latest_batch_preserves_current_fresh_historical_opportunity():
    discovery, domain = service(posting())
    result = dashboard(domain, discovery)
    assert result["batch"]["id"] == "empty-new"
    assert len(result["opportunities"]) == 1
