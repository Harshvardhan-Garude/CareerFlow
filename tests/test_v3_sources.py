import asyncio
from copy import deepcopy
from datetime import datetime, timedelta, timezone
import json

import pytest

from careerflow.retrieval import RetrievalError
from careerflow.v2_discovery import V2Discovery, normalize_job
from careerflow.v3_sources import SourceError, V3Sources, trusted_employer_page


NOW = datetime(2026, 12, 11, tzinfo=timezone.utc)
COMPANY = {"id": "google", "name": "Google", "careers_url": "https://careers.google.com/", "ats": None}


def run(value):
    return asyncio.run(value)


def posting(url="https://careers.google.com/jobs/1", **changes):
    item = {"@type": "JobPosting", "url": url, "title": "Backend Software Engineer",
            "description": "Build Python APIs and maintain reliable production services. " * 8,
            "hiringOrganization": {"@type": "Organization", "name": "Google"},
            "datePosted": "2026-12-10T00:00:00Z", "validThrough": "2027-01-01T00:00:00Z",
            "identifier": {"value": "role-1"}, "jobLocation": {"address": {"addressLocality": "New York", "addressRegion": "NY", "addressCountry": "US"}}}
    item.update(changes)
    return item


def document(url="https://careers.google.com/jobs/1", structured=False, **changes):
    result = {"url": url, "title": "Backend Software Engineer", "markdown": "# Backend Software Engineer\n" + "Build Python APIs. " * 25}
    if structured:
        result.update(html='<script type="application/ld+json">' + json.dumps(posting(url)) + '</script><a href="' + url + '/apply">Apply now</a>', http_status=200)
    result.update(changes)
    return result


class Retriever:
    provider = "firecrawl-direct"
    def __init__(self, docs=None, pages=None):
        self.docs = docs if docs is not None else [{"url": "https://careers.google.com/jobs/1", "title": "Backend Software Engineer", "description": "Search snippet only"}]
        self.pages = pages or {}
        self.calls = []

    async def search(self, query, limit=5):
        self.calls.append(("search", query))
        if isinstance(self.docs, Exception): raise self.docs
        return {"provider": self.provider, "mode": "LIVE", "retrieved_at": NOW.isoformat(), "documents": deepcopy(self.docs)}

    async def scrape(self, url):
        self.calls.append(("scrape", url))
        result = self.pages.get(url, document(url))
        if isinstance(result, Exception): raise result
        return {"provider": self.provider, "mode": "LIVE", "retrieved_at": NOW.isoformat(), "documents": [deepcopy(result)]}


class Base:
    def __init__(self, retriever=None, companies=None):
        self.retriever = retriever or Retriever()
        self.companies = companies or [deepcopy(COMPANY)]
        self.ats_calls = 0
    def watchlist(self, include_demo=False): return deepcopy(self.companies)
    def _retriever(self): return self.retriever
    def _ats_jobs(self, company, *args, **kwargs):
        self.ats_calls += 1
        return []
    async def retrieve_job(self, job):
        self.ats_calls += 1
        return {**job, "ats_called": True}


def setup(tmp_path, retriever=None, companies=None, clock=None):
    base = Base(retriever, companies)
    return V3Sources(base, tmp_path, clock=clock or (lambda: NOW)), base, base.retriever


def test_markdown_remains_review_and_search_never_receives_private_preferences(tmp_path):
    source, _, retrieval = setup(tmp_path)
    jobs = run(source.discover_company("google", preferences={"roles": ["PRIVATE_CANDIDATE_FACT"], "email": "private@example.test"}))
    assert jobs[0]["verification_status"] == "SOURCE_RETRIEVED" and not jobs[0]["open_verified"]
    assert not source.trusted_employer_page(jobs[0])
    assert "PRIVATE" not in str(retrieval.calls) and "private@" not in str(retrieval.calls)
    assert [c[0] for c in retrieval.calls] == ["search", "scrape"]


def test_structured_employer_page_requires_real_current_availability_evidence(tmp_path):
    retrieval = Retriever(pages={"https://careers.google.com/jobs/1": document(structured=True)})
    source, _, _ = setup(tmp_path, retrieval)
    job = run(source.discover_company("google"))[0]
    assert job["verification_status"] == "OPEN_VERIFIED"
    assert trusted_employer_page(job, COMPANY, NOW)
    assert job["location"] == "New York, NY, US"
    altered = deepcopy(job)
    altered["description"] += "An invented qualification"
    assert not trusted_employer_page(altered, COMPANY, NOW)
    assert not trusted_employer_page(job, {**COMPANY, "careers_url": "https://other.example/"}, NOW)


@pytest.mark.parametrize("change", ["expired", "unknown_date", "wrong_employer", "missing_apply", "generic_apply", "status_missing", "login", "closed", "changed_url"])
def test_no_false_open_label_for_incomplete_or_wrong_page_evidence(tmp_path, change):
    row = document(structured=True)
    item = posting()
    if change == "expired": item["validThrough"] = "2026-01-01T00:00:00Z"
    if change == "unknown_date": item.pop("validThrough")
    if change == "wrong_employer": item["hiringOrganization"]["name"] = "Other Employer"
    if change == "changed_url": item["url"] = "https://careers.google.com/jobs/2"
    row["html"] = '<script type="application/ld+json">' + json.dumps(item) + '</script>'
    if change != "missing_apply": row["html"] += '<a href="/jobs/1/apply">Apply now</a>'
    if change == "generic_apply": row["html"] = row["html"].replace('/jobs/1/apply', '/generic-application')
    if change == "status_missing": row.pop("http_status")
    if change == "login": row["html"] += "<p>Sign in to view</p>"
    if change == "closed": row["html"] += "<p>No longer accepting applications</p>"
    source, _, _ = setup(tmp_path, Retriever(pages={row["url"]: row}))
    job = run(source.discover_company("google"))[0]
    assert not job["open_verified"] and not source.trusted_employer_page(job)


def test_search_and_scrape_caps_persist_and_cache_survives_restart(tmp_path):
    docs = [{"url": f"https://careers.google.com/jobs/{i}", "title": "Software Engineer"} for i in range(6)]
    source, base, retrieval = setup(tmp_path, Retriever(docs=docs))
    result = run(source.company("google"))
    assert len(result["jobs"]) == 6
    assert sum(c[0] == "search" for c in retrieval.calls) == 1
    assert sum(c[0] == "scrape" for c in retrieval.calls) == 2
    assert all(not j["open_verified"] for j in result["jobs"])
    second = V3Sources(base, tmp_path, clock=lambda: NOW)
    assert run(second.company("google"))["cache_hit"]
    with pytest.raises(SourceError, match="CAP_REACHED"):
        run(second.from_url("https://careers.google.com/jobs/new", "google"))
    assert len(retrieval.calls) == 3
    assert second.company_status("google")["provider_requests_reserved"] == 3


def test_one_failed_scrape_preserves_other_jobs_and_never_repeats_unknown(tmp_path):
    docs = [{"url": f"https://careers.google.com/jobs/{i}", "title": "Software Engineer"} for i in [1, 2]]
    retrieval = Retriever(docs, {docs[0]["url"]: RetrievalError("timeout")})
    source, base, _ = setup(tmp_path, retrieval)
    result = run(source.company("google"))
    assert result["status"] == "PARTIAL" and len(result["jobs"]) == 2
    assert result["jobs"][1]["verification_status"] == "SOURCE_RETRIEVED"
    with pytest.raises(SourceError, match="TIMEOUT"):
        run(source.retrieve_job(result["jobs"][0]))
    after = V3Sources(base, tmp_path, clock=lambda: NOW + timedelta(days=2))
    with pytest.raises(SourceError, match="UNRESOLVED"):
        run(after.company("google"))
    assert len(retrieval.calls) == 3


def test_auth_failure_has_no_fallback_and_other_company_can_complete(tmp_path):
    source, base, retrieval = setup(tmp_path, Retriever(docs=RetrievalError("authentication_failed", http_status=401)),
                                    companies=[COMPANY, {"id": "adobe", "name": "Adobe", "careers_url": "https://careers.adobe.com/", "ats": None}])
    with pytest.raises(SourceError, match="AUTHENTICATION_FAILED"): run(source.company("google"))
    retrieval.docs = []
    result = run(source.company("adobe"))
    assert result["company_id"] == "adobe"
    with pytest.raises(SourceError, match="AUTHENTICATION_FAILED"): run(source.company("google"))
    assert source.company_status("google")["status"] == "BLOCKED"
    assert sum("careers.google.com" in c[1] for c in retrieval.calls) == 1


def test_external_search_hits_and_private_query_values_are_not_fetched(tmp_path):
    docs = [{"url": "https://attacker.example/jobs/1", "title": "Software Engineer"},
            {"url": "https://careers.google.com/jobs/1?email=private%40example.test&jobId=123", "title": "Software Engineer"}]
    source, _, retrieval = setup(tmp_path, Retriever(docs=docs))
    result = run(source.company("google"))
    assert result["cross_domain_search_hits_excluded"] == 1
    assert all("attacker" not in call[1] and "private" not in call[1] for call in retrieval.calls)
    assert retrieval.calls[-1][1] == "https://careers.google.com/jobs/1?jobId=123"
    with pytest.raises(SourceError): run(source.from_url("http://127.0.0.1/private", "google"))


def test_no_gateway_fallback_and_ats_path_never_uses_paid_retrieval(tmp_path):
    ats = {"id": "ramp", "name": "Ramp", "ats": "ashby", "board_id": "ramp", "careers_url": "https://ramp.com/careers"}
    source, base, retrieval = setup(tmp_path, companies=[COMPANY, ats])
    retrieval.provider = "nasiko-mcp"
    with pytest.raises(SourceError, match="DIRECT_PUBLIC_PROVIDER_REQUIRED"): run(source.company("google"))
    run(source.company("ramp"))
    result = run(source.retrieve_job({"company_id": "ramp", "application_url": "https://jobs.ashbyhq.com/ramp/abc"}))
    assert result["ats_called"] and base.ats_calls == 2 and retrieval.calls == []
    with pytest.raises(SourceError, match="IDENTITY_REQUIRED"):
        run(source.retrieve_job({"company_id": "ramp", "application_url": "https://ramp.com/missing-job-id"}))


def test_actual_recovered_watchlist_coverage_is_explicit_and_offline(tmp_path):
    base = V2Discovery(tmp_path / "base")
    source = V3Sources(base, tmp_path / "cache", retrieval=Retriever(), clock=lambda: NOW)
    result = source.coverage()
    assert result["companies_configured"] == 30 and result["companies_not_checked"] == 30
    assert result["companies_checked"] == 0 and result["official_ats_configured"] == 1
    assert {c["company_id"] for c in result["companies"]} >= {"stripe", "databricks", "snowflake", "workday", "qualcomm"}
