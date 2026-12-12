from datetime import datetime, timedelta, timezone
from concurrent.futures import ThreadPoolExecutor
import json
import threading

import httpx
import pytest

from careerflow.hunter import HunterProvider, HunterBlocked, account_metadata

NOW = datetime(2026, 12, 11, 18, tzinfo=timezone.utc)


def account(shared=True, remaining=50):
    quotas = {"searches": {"used": 0, "available": 50, "remaining": remaining},
              "verifications": {"used": 0, "available": 100, "remaining": 100}}
    if shared:
        quotas["credits"] = {"used": 0, "available": 50, "remaining": remaining}
    return {"data": {"first_name": "PRIVATE_ACCOUNT_NAME", "email": "PRIVATE_ACCOUNT_EMAIL",
                     "plan_name": "Free", "reset_date": "2027-01-12", "requests": quotas}}


def contact(name="Casey Example"):
    return {"id": "public-contact", "name": name, "employer_domain": "example.com",
            "current_employer_verified": True, "relevance": "ENGINEERING",
            "source_url": "https://example.com/team", "checked_at": NOW.isoformat()}


def result(email="casey@example.com", provenance="inferred", status="valid"):
    return {"data": {"email": email, "score": 95, "provenance": provenance,
                     "verification": {"status": status, "date": "2026-12-11"},
                     "sources": [], "phone_number": "PRIVATE_PHONE_EXCLUDED"}}


def client(tmp_path, finder=None, shared=True, remaining=50, **kwargs):
    calls = []
    def handler(request):
        calls.append(request)
        assert request.headers["X-API-KEY"] == "synthetic-hunter-key"
        assert "api_key" not in request.url.params
        if request.url.path.endswith("/account"):
            return httpx.Response(200, json=account(shared, remaining))
        assert request.url.path.endswith("/email-finder")
        if finder:
            return finder(request)
        return httpx.Response(200, json=result(), headers={"X-Credits-Used": "1", "X-Credits-Unit": "credit" if shared else "search"})
    provider = HunterProvider("synthetic-hunter-key", tmp_path, transport=httpx.MockTransport(handler),
                              clock=lambda: NOW, min_interval_seconds=0, sleeper=lambda n: None, **kwargs)
    return provider, calls


def test_account_shared_pool_uses_remaining_and_does_not_store_identity(tmp_path):
    provider, calls = client(tmp_path, remaining=7)
    metadata = provider.check_account()
    assert metadata["quota_mode"] == "SHARED_POOL"
    assert metadata["safe_remaining"] == 7
    assert "PRIVATE_ACCOUNT" not in json.dumps(provider.status())
    assert provider.status()["lookup_attempts"] == 0


def test_separate_quotas_never_spend_verification_balance(tmp_path):
    provider, _ = client(tmp_path, shared=False, remaining=1)
    provider.check_account()
    value = provider.find_email(contact(), run_id="run")
    assert value["credits_unit"] == "search"
    assert provider.status()["account"]["safe_remaining"] == 0
    with pytest.raises(HunterBlocked, match="QUOTA_EXHAUSTED"):
        provider.find_email(contact("Other Person"), run_id="run")


def test_quota_available_is_not_remaining():
    data = account()["data"]
    del data["requests"]["credits"]["remaining"]
    with pytest.raises(HunterBlocked, match="QUOTA_UNAVAILABLE"):
        account_metadata(data)


def test_committed_result_reused_after_restart_and_inferred_labeled(tmp_path):
    provider, calls = client(tmp_path)
    provider.check_account()
    value = provider.find_email(contact(), run_id="run")
    restarted, replay_calls = client(tmp_path)
    repeated = restarted.find_email(contact(), run_id="other-run")
    assert repeated["result_id"] == value["result_id"] and repeated["cache_hit"]
    assert repeated["provenance"] == "inferred" and not repeated["delivery_guaranteed"]
    assert not replay_calls and len(calls) == 2
    assert "PRIVATE_PHONE" not in json.dumps(value)


def test_initial_limit_is_persisted_and_counts_calls_across_runs(tmp_path):
    provider, _ = client(tmp_path)
    provider.check_account()
    for name in ("One Person", "Two Person", "Three Person"):
        provider.find_email(contact(name), run_id=name.replace(" ", "-"))
    restarted, _ = client(tmp_path, max_lookups=5)
    with pytest.raises(HunterBlocked, match="INITIAL_LOOKUP_LIMIT"):
        restarted.find_email(contact("Four Person"), run_id="four")
    assert restarted.status()["max_lookups"] == 3


def test_unknown_timeout_is_reserved_and_blocks_new_calls_after_restart(tmp_path):
    def fail(request):
        raise httpx.ReadTimeout("PRIVATE_PROVIDER_TEXT")
    provider, calls = client(tmp_path, fail)
    provider.check_account()
    with pytest.raises(HunterBlocked, match="OUTCOME_UNKNOWN") as error:
        provider.find_email(contact(), run_id="run")
    assert "PRIVATE" not in str(error.value)
    restarted, replay = client(tmp_path)
    with pytest.raises(HunterBlocked, match="RECONCILIATION"):
        restarted.find_email(contact("Other Person"), run_id="run")
    assert not replay and restarted.status()["outstanding_reserved"] == 1


def test_missing_credit_headers_block_even_when_result_looks_successful(tmp_path):
    provider, _ = client(tmp_path, lambda _: httpx.Response(200, json=result()))
    provider.check_account()
    with pytest.raises(HunterBlocked, match="ACCOUNTING_UNAVAILABLE"):
        provider.find_email(contact(), run_id="run")
    assert provider.status()["unknown_or_pending"] == 1


@pytest.mark.parametrize("status", ["accept_all", "unknown"])
def test_verification_categories_are_preserved(tmp_path, status):
    provider, _ = client(tmp_path, lambda _: httpx.Response(200, json=result(status=status), headers={"X-Credits-Used":"1","X-Credits-Unit":"credit"}))
    provider.check_account()
    assert provider.find_email(contact(), run_id="run")["verification_status"] == status.upper()


def test_no_result_never_fabricates_address_and_zero_cost_refunds(tmp_path):
    provider, _ = client(tmp_path, lambda _: httpx.Response(200, json={"data":None}, headers={"X-Credits-Used":"0","X-Credits-Unit":"credit"}))
    provider.check_account()
    value = provider.find_email(contact(), run_id="run")
    assert value["email"] is None and value["verification_status"] == "UNAVAILABLE"
    assert provider.status()["account"]["safe_remaining"] == 50


def test_safe_rate_retry_is_bounded_and_counts_attempts(tmp_path):
    count = 0
    def rate(request):
        nonlocal count
        count += 1
        return httpx.Response(429, headers={"X-Credits-Used":"0", "X-Credits-Unit":"credit", "Retry-After":"1"})
    provider, _ = client(tmp_path, rate)
    provider.check_account()
    with pytest.raises(HunterBlocked, match="RATE_LIMITED"):
        provider.find_email(contact(), run_id="run")
    assert count == 2 and provider.status()["lookup_attempts"] == 2


def test_concurrent_call_cannot_repeat_inflight_lookup(tmp_path):
    started, release = threading.Event(), threading.Event()
    def slow(request):
        started.set();release.wait(5)
        return httpx.Response(200,json=result(),headers={"X-Credits-Used":"1","X-Credits-Unit":"credit"})
    first, calls = client(tmp_path, slow)
    second, other_calls = client(tmp_path)
    first.check_account()
    with ThreadPoolExecutor(max_workers=2) as pool:
        future = pool.submit(first.find_email, contact(), run_id="run")
        assert started.wait(2)
        try:
            with pytest.raises(HunterBlocked, match="RECONCILIATION"):
                second.find_email(contact(), run_id="run")
        finally:
            release.set()
        future.result()
    assert not other_calls and len(calls) == 2


@pytest.mark.parametrize("change", [{"current_employer_verified":False},{"relevance":"LOW"},
    {"employer_domain":"gmail.com"},{"name":"Onlyone"},{"checked_at":"2020-01-01T00:00:00Z"}])
def test_unverified_or_irrelevant_contacts_never_make_request(tmp_path, change):
    provider, calls = client(tmp_path)
    with pytest.raises(HunterBlocked, match="VERIFIED_RELEVANT"):
        provider.find_email({**contact(), **change}, run_id="run")
    assert not calls


def test_mismatched_email_domain_does_not_escape_private_result(tmp_path):
    provider, _ = client(tmp_path, lambda _:httpx.Response(200,json=result(email="casey@unrelated.example"),headers={"X-Credits-Used":"1","X-Credits-Unit":"credit"}))
    provider.check_account()
    with pytest.raises(HunterBlocked,match="INVALID_RESULT"):
        provider.find_email(contact(),run_id="run")
    assert provider.status()["actual_used_by_unit"]["credit"] == 1


def test_account_refresh_cannot_restore_locally_reserved_credit(tmp_path):
    provider, _ = client(tmp_path)
    provider.check_account();provider.find_email(contact(),run_id="run")
    assert provider.check_account()["safe_remaining"] == 49


def test_missing_key_does_not_reserve_but_can_read_completed_cache(tmp_path):
    provider, _ = client(tmp_path)
    provider.check_account()
    value = provider.find_email(contact(), run_id="first")
    unavailable = HunterProvider("", tmp_path, clock=lambda: NOW)
    cached = unavailable.find_email(contact(), run_id="replay")
    assert cached["cache_hit"] and cached["result_id"] == value["result_id"]
    with pytest.raises(HunterBlocked, match="AUTHORIZATION_REQUIRED"):
        unavailable.find_email(contact("Other Person"), run_id="second")
    assert unavailable.status()["lookup_attempts"] == 1
    assert unavailable.status()["unknown_or_pending"] == 0
