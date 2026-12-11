import httpx
import pytest

from careerflow.providers import GreenhouseProvider, PolicyResearch, html_text
from careerflow.telemetry import LocalTelemetry, NasikoRouter


def test_greenhouse_preserves_full_description_deduplicates_and_marks_live():
    calls = []
    def respond(request):
        calls.append(str(request.url))
        assert request.method == "GET"
        return httpx.Response(200, json={"jobs": [
            {"id": 10, "requisition_id": "eng-1", "title": "Backend Engineer", "content": "<h2>Requirements</h2><p>Python and SQL APIs.</p><h2>Preferred qualifications</h2><p>Docker.</p><h2>Benefits</h2><p>Full description retained.</p>", "absolute_url": "https://example.com/job/10"},
            {"id": 11, "requisition_id": "eng-1", "title": "Duplicate post", "content": "duplicate"},
        ]})
    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        jobs = GreenhouseProvider(client).discover("example", {"roles": ["Backend Engineer"]})
    assert len(jobs) == 1
    job = jobs[0]
    assert job["mode"] == "LIVE"
    assert job["requirements"] == ["Python", "SQL", "APIs"]
    assert job["preferred"] == ["Docker"]
    assert job["deadline"] is None
    assert job["posted_at"] is None
    assert "Full description retained." in job["description"]
    assert "content=true" in calls[0]


def test_greenhouse_fetches_missing_full_description():
    def respond(request):
        if request.url.path.endswith("/jobs"):
            return httpx.Response(200, json={"jobs": [{"id": 7, "title": "Engineer"}]})
        return httpx.Response(200, json={"content": "<p>Actual full job text</p>", "company_name": "Example"})
    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        job = GreenhouseProvider(client).discover("example")[0]
    assert job["description"] == "Actual full job text"
    assert job["requirements_classified"] is False
    assert job["requirements"] == []


def test_greenhouse_rejects_arbitrary_url_before_network():
    with pytest.raises(ValueError):
        GreenhouseProvider().discover("http://127.0.0.1/private")


def test_greenhouse_failure_never_returns_fixture():
    with httpx.Client(transport=httpx.MockTransport(lambda request: httpx.Response(429))) as client:
        with pytest.raises(httpx.HTTPStatusError):
            GreenhouseProvider(client).discover("example")


def test_html_is_plain_text_and_scripts_removed():
    assert html_text("&lt;p&gt;Python &amp;amp; SQL&lt;/p&gt;<script>steal()</script>") == "Python & SQL"


def test_google_live_verification_cache_and_unknown_referral(tmp_path):
    calls = []
    def respond(request):
        calls.append(request)
        return httpx.Response(200, text="<p>You can apply to up to three jobs within a rolling 30 day window.</p><p>You must wait 90 days before re-applying for the same job.</p>")
    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        research = PolicyResearch(tmp_path, client)
        policy = research.research("google", "live")
        cached = research.research("google", "live")
    assert len(calls) == 1
    assert policy["status"] == "VERIFIED"
    assert policy["mode"] == "LIVE"
    assert policy["application_limit"] == 3
    assert policy["reapply_days"] == 90
    assert policy["referral_before_apply"] is None
    assert cached["cached"] is True


def test_changed_or_failed_policy_source_fails_closed(tmp_path):
    with httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200, text="New hiring rules."))) as client:
        policy = PolicyResearch(tmp_path, client).research("google", "live")
    assert policy["status"] == "UNKNOWN"
    assert policy["application_limit"] is None
    assert policy["reapply_days"] is None


def test_fixture_is_not_live_and_unknown_company_stays_unknown(tmp_path):
    research = PolicyResearch(tmp_path)
    policy = research.research("google", "fixture")
    assert policy["mode"] == "FIXTURE"
    assert policy["verified_at"] == "2026-12-11T00:00:00+00:00"
    assert research.research("unreviewed-company", "live")["status"] == "UNKNOWN"


def test_optional_router_records_measured_metadata_without_prompt_or_key(tmp_path):
    log = tmp_path / "trace.jsonl"
    with httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200, json={
        "choices": [{"message": {"content": "Grounded explanation"}}], "usage": {"total_tokens": 12},
    }))) as client:
        router = NasikoRouter("https://router.example.invalid/v1", "test-secret", "fixture-model",
                              LocalTelemetry(log), client)
        result = router.complete([{"role": "user", "content": "Private candidate facts"}], "wf-test")
    assert result["usage"]["total_tokens"] == 12
    assert result["usage"]["prompt_tokens"] is None
    assert "Private candidate" not in log.read_text()
    assert "test-secret" not in log.read_text()


def test_optional_router_missing_configuration_is_explicit(monkeypatch):
    for name in ("OPENAI_API_KEY", "OPENAI_BASE_URL", "OPENAI_MODEL"):
        monkeypatch.delenv(name, raising=False)
    with pytest.raises(ValueError, match="unavailable"):
        NasikoRouter().complete([])
