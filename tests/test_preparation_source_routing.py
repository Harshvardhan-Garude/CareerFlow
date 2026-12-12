"""Reviewed employer adapters must agree before private consent is requested."""
import asyncio
import json
import httpx
import pytest
from careerflow.v2_discovery import V2Discovery, DiscoveryError
from careerflow.employer_sources import EmployerSources

URL = "https://www.pinterestcareers.com/jobs?gh_jid=8213988"
DESCRIPTION = "<h2>Requirements</h2><p>Python and SQL.</p>" + "<p>Build reliable analytics services.</p>" * 20

class NoPaidRetrieval:
    async def scrape(self, url):
        raise AssertionError("Mapped employer retrieval must not invoke a paid scraper")

def make_job(url=URL, **extra):
    return {"company_id":"pinterest", "company":"Pinterest", "title":"Analytics Engineer",
            "application_url":url, "source_post_id":"8213988", **extra}

def test_preview_and_preparation_share_greenhouse_description_without_watchlist_mutation(tmp_path):
    requests=[]
    def respond(request):
        requests.append(str(request.url))
        assert str(request.url)=="https://boards-api.greenhouse.io/v1/boards/pinterest/jobs/8213988"
        return httpx.Response(200,json={"id":8213988,"title":"Analytics Engineer","content":DESCRIPTION,
            "absolute_url":URL,"location":{"name":"United States"},"first_published":"2026-12-01T12:00:00Z"})
    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        discovery=V2Discovery(tmp_path/"source",http_client=client,retrieval=NoPaidRetrieval())
        before=discovery.path.read_bytes()
        verifier=EmployerSources(discovery,tmp_path/"employers",http_client=client)
        preview=verifier.verify(make_job())
        prepared=asyncio.run(discovery.retrieve_job(preview))
        assert discovery.path.read_bytes()==before
        assert len(discovery.watchlist())==30
        for field in ("description","requirements","preferred","mentioned_skills","title","application_url","source_url","provider"):
            assert preview[field]==prepared[field]
        assert prepared["provider"]=="greenhouse" and prepared["open_verified"]
        assert len(requests)==2

@pytest.mark.parametrize("url",[
    "https://unrelated.example/jobs?gh_jid=8213988",
    "https://www.pinterestcareers.com.unrelated.example/jobs?gh_jid=8213988",
    "https://www.pinterestcareers.com:8443/jobs?gh_jid=8213988",
    "http://www.pinterestcareers.com/jobs?gh_jid=8213988",
])
def test_arbitrary_host_cannot_claim_reviewed_employer_mapping(tmp_path,url):
    with httpx.Client(transport=httpx.MockTransport(lambda _:pytest.fail("No provider request permitted"))) as client:
        discovery=V2Discovery(tmp_path,http_client=client,retrieval=NoPaidRetrieval())
        with pytest.raises(DiscoveryError,match="EMPLOYER_HOST_MISMATCH"):
            asyncio.run(discovery.retrieve_job(make_job(url)))

def test_conflicting_post_identifiers_stop_before_provider_request(tmp_path):
    discovery=V2Discovery(tmp_path,retrieval=NoPaidRetrieval())
    with pytest.raises(DiscoveryError,match="CONFLICTING_ATS_IDENTITY"):
        asyncio.run(discovery.retrieve_job(make_job(source_post_id="999")))

def test_unsupported_post_identity_stops_before_provider_request(tmp_path):
    discovery=V2Discovery(tmp_path,retrieval=NoPaidRetrieval())
    with pytest.raises(DiscoveryError,match="INVALID_ATS_IDENTITY"):
        asyncio.run(discovery.retrieve_job(make_job("https://www.pinterestcareers.com/jobs?gh_jid=not-numeric",source_post_id=None)))

def test_mapping_works_with_query_post_and_no_imported_source_id(tmp_path):
    calls=[]
    def respond(request):
        calls.append(str(request.url))
        return httpx.Response(404)
    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        discovery=V2Discovery(tmp_path,http_client=client,retrieval=NoPaidRetrieval())
        result=asyncio.run(discovery.retrieve_job(make_job(source_post_id=None)))
        assert result["verification_status"]=="CLOSED"
        assert calls==["https://boards-api.greenhouse.io/v1/boards/pinterest/jobs/8213988"]
