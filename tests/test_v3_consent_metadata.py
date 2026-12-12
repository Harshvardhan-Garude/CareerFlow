from copy import deepcopy
from datetime import datetime, timezone

import pytest

from careerflow.memory import GraphMemory
from careerflow.v2 import ActivityBlocked, V2Service


NOW = datetime(2026, 12, 11, tzinfo=timezone.utc)


class NoNetworkModel:
    provider = "openai"
    def structured(self, *args, **kwargs):
        raise AssertionError("Consent metadata regressions must not make model calls")


class ConfiguredATS:
    def watchlist(self, include_demo=False):
        return [{"id": "palantir", "name": "Palantir", "ats": "lever", "board_id": "palantir"}]


@pytest.fixture
def setup(tmp_path):
    service = V2Service(tmp_path / "v2", llm=NoNetworkModel(), discovery=ConfiguredATS(),
                        memory_factory=lambda p: GraphMemory(p, mode="local"), clock=lambda: NOW)
    service.upsert_profile({"id": "private", "name": "Private Example", "skills": ["Python"], "evidence": [
        {"id": "python-api", "verified": True, "claim": "Built production Python APIs.", "skills": ["Python", "APIs"]}]})
    job = service.import_job({"company_id": "palantir", "company": "Palantir", "title": "Software Engineer",
                              "requisition_id": "post-123", "source_post_id": "post-123", "description": "Build Python APIs.",
                              "requirements": ["Python", "APIs"], "location": "Chicago, IL", "provider": "lever", "mode": "LIVE",
                              "source_url": "https://api.lever.co/v0/postings/palantir",
                              "application_url": "https://jobs.lever.co/palantir/post-123", "verification_status": "OPEN_VERIFIED", "open_verified": True})
    run = service.create_run(job["id"], "private")
    before = service.consent_preview(run["id"])
    service.grant_consent(run["id"], before["payload_hash"], before["profile_version"])
    yield service, job, run, before
    service.close()


def test_same_configured_ats_board_to_detail_preserves_exact_approved_packet(setup):
    service, job, run, before = setup
    old_consent = deepcopy(service.run(run["id"])["consent"])
    result = service.import_job({**job, "source_url": "https://api.lever.co/v0/postings/palantir/post-123",
                                 "retrieved_at": NOW.isoformat(), "provenance": [{"source": "lever-detail"}]})
    assert result["source_url"].endswith("/post-123")
    assert result["content_hash"] == job["content_hash"] and result["version"] == job["version"]
    after = service.consent_preview(run["id"])
    assert after["preview"] == before["preview"] and after["payload_hash"] == before["payload_hash"]
    assert service.run(run["id"])["consent"] == old_consent
    service._authorize(service.run(run["id"]))
    # An identical second detail fetch must not rehash the provenance that was
    # deliberately excluded from the first metadata-only transition.
    again = service.import_job(result)
    assert again["content_hash"] == job["content_hash"]
    assert service.consent_preview(run["id"])["payload_hash"] == before["payload_hash"]
    back_to_board = service.import_job({**again, "source_url": job["source_url"]})
    assert back_to_board["content_hash"] == job["content_hash"]


@pytest.mark.parametrize("change", [
    {"description": "Build Python APIs and operate a new payment system."},
    {"verification_status": "CLOSED", "open_verified": False},
    {"deadline": "2026-12-12T00:00:00Z"},
    {"requirements": ["Python", "Kubernetes"]},
    {"source_post_id": "other-post"},
    {"source_url": "https://api.lever.co/v0/postings/other/post-123"},
    {"source_url": "https://api.lever.co/v0/postings/palantir/other-post"},
    {"source_url": "https://attacker.example/v0/postings/palantir/post-123"},
])
def test_actual_content_identity_availability_or_source_authority_changes_still_invalidate(setup, change):
    service, job, run, before = setup
    fresh = {**job, "source_url": "https://api.lever.co/v0/postings/palantir/post-123", **change}
    result = service.import_job(fresh)
    assert result["content_hash"] != job["content_hash"]
    assert service.run(run["id"])["consent"] is None
    with pytest.raises(ActivityBlocked, match="PRIVATE_CONSENT_REQUIRED"):
        service._authorize(service.run(run["id"]))


def test_unconfigured_ats_source_does_not_receive_metadata_exception(setup):
    service, job, run, _ = setup
    service.discovery = None
    service.import_job({**job, "source_url": "https://api.lever.co/v0/postings/palantir/post-123"})
    assert service.run(run["id"])["consent"] is None
