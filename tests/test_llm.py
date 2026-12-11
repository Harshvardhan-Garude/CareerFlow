from concurrent.futures import ThreadPoolExecutor
from datetime import datetime,timezone
from decimal import Decimal
import json
import threading

import httpx
from openai import OpenAI
import pytest

from careerflow.fixtures import build_fixtures
from careerflow.llm import LLMService, ModelPrice, ModelUnavailable, ProviderOutcomeUnknown, StructuredOutputError, OFFICIAL_OPENAI_BASE_URL
from careerflow.llm_budget import BudgetLedger, BudgetBlocked, BudgetExceeded, RequestAlreadyAttempted


@pytest.fixture
def sample():
    fixtures=build_fixtures(datetime(2026,12,11,tzinfo=timezone.utc))
    return fixtures["candidate"],fixtures["jobs"][0]


def fit_output():
    return {"score":90,"required_matches":[{"requirement":"Python","evidence_id":"exp-api","explanation":"Verified backend experience."}],
            "preferred_matches":[],"missing_qualifications":[],"seniority_alignment":"ALIGNED","summary":"Strong backend evidence; heuristic score."}


def response_body(output=None,usage=True,finish="stop"):
    result={"id":"chatcmpl-fixture","object":"chat.completion","created":1,"model":"gpt-5.4-mini",
            "choices":[{"index":0,"message":{"role":"assistant","content":json.dumps(output or fit_output()),"refusal":None},"finish_reason":finish}]}
    if usage:result["usage"]={"prompt_tokens":100,"completion_tokens":200,"total_tokens":300}
    return result


def service(tmp_path,body=None,handler=None,limit="2.50"):
    calls=[]
    def respond(request):
        calls.append(request)
        return handler(request) if handler else httpx.Response(200,json=body or response_body(),headers={"x-request-id":"req-fixture"})
    sdk=OpenAI(api_key="test-only-credential",base_url=OFFICIAL_OPENAI_BASE_URL,max_retries=0,
               http_client=httpx.Client(transport=httpx.MockTransport(respond)))
    instance=LLMService("openai",api_key="test-only-credential",ledger=BudgetLedger(tmp_path/"budget.sqlite3",operational_limit_usd=limit),client=sdk)
    return instance,calls


def test_paid_structured_result_uses_official_sdk_and_cached_second_call(tmp_path,sample):
    instance,calls=service(tmp_path)
    first=instance.fit(*sample)
    second=instance.fit(*sample)
    assert first["data"]["score"]==90
    assert first["mode"]=="LIVE" and not first["cache_hit"]
    assert second["cache_hit"] and second["cost_usd"]==0
    assert len(calls)==1
    assert calls[0].url.host=="api.openai.com"
    request=json.loads(calls[0].content)
    assert request["reasoning_effort"]=="none"
    assert request["max_completion_tokens"]==900
    assert request["service_tier"]=="default" and request["store"] is False
    assert "tools" not in request and "web_search" not in str(request)
    assert request["response_format"]["json_schema"]["strict"]
    assert first["cost_usd"]==0.000975
    assert instance.status()["budget"]["accounted_spend_usd"]==0.000975
    assert instance.status()["live_verified_in_this_process"] is True


def test_cache_reused_after_service_restart(tmp_path,sample):
    instance,calls=service(tmp_path)
    instance.fit(*sample)
    restarted,new_calls=service(tmp_path)
    assert restarted.fit(*sample)["cache_hit"]
    assert not new_calls


def test_valid_cache_is_available_without_credentials_and_during_unresolved_other_call(tmp_path,sample):
    instance,calls=service(tmp_path)
    instance.fit(*sample)
    instance.ledger.reserve("a"*64,operation="strategy",provider="openai",model="gpt-5.4-mini",amount_usd="0.02",input_bound=10000,output_cap=900)
    unavailable=LLMService("openai",api_key=None,ledger=instance.ledger)
    result=unavailable.fit(*sample)
    assert result["cache_hit"] and result["cost_usd"]==0
    assert result["budget"]["paid_calls_blocked"]
    assert len(calls)==1


def test_offline_is_explicit_and_makes_no_paid_attempt(tmp_path,sample):
    instance=LLMService.from_env({"LLM_PROVIDER":"offline"},ledger=BudgetLedger(tmp_path/"budget.sqlite3"))
    result=instance.fit(*sample)
    assert result["mode"]=="LOCAL" and result["usage"] is None
    assert result["cost_usd"]==0
    assert instance.ledger.status()["attempt_count"]==0
    assert instance.status()["configured"] and not instance.status()["live_verified_in_this_process"]


def test_direct_key_ignores_nasiko_legacy_environment(tmp_path):
    env={"LLM_PROVIDER":"openai","CAREERFLOW_OPENAI_API_KEY":"test-direct","OPENAI_API_KEY":"test-router",
         "OPENAI_BASE_URL":"https://router.example.test/v1"}
    instance=LLMService.from_env(env,ledger=BudgetLedger(tmp_path/"budget.sqlite3"))
    assert instance.api_key=="test-direct"
    assert instance.base_url==OFFICIAL_OPENAI_BASE_URL
    assert instance.status()["configured"] and not instance.status()["live_verified_in_this_process"]
    assert "test-direct" not in str(instance.status())


def test_legacy_key_requires_opt_in_and_explicit_official_base(tmp_path,sample):
    ledger=BudgetLedger(tmp_path/"budget.sqlite3")
    instance=LLMService.from_env({"LLM_PROVIDER":"openai","OPENAI_API_KEY":"legacy"},ledger=ledger)
    with pytest.raises(ModelUnavailable):instance.fit(*sample)
    with pytest.raises(ValueError):LLMService.from_env({"LLM_PROVIDER":"openai","OPENAI_API_KEY":"legacy","CAREERFLOW_ALLOW_LEGACY_OPENAI_KEY":"true"},ledger=ledger)
    instance=LLMService.from_env({"LLM_PROVIDER":"openai","OPENAI_API_KEY":"legacy","CAREERFLOW_ALLOW_LEGACY_OPENAI_KEY":"true","OPENAI_BASE_URL":OFFICIAL_OPENAI_BASE_URL},ledger=ledger)
    assert instance.configured


def test_nasiko_needs_separate_key_and_reviewed_prices(tmp_path):
    ledger=BudgetLedger(tmp_path/"budget.sqlite3")
    with pytest.raises(ValueError):LLMService.from_env({"LLM_PROVIDER":"nasiko","OPENAI_API_KEY":"not-nasiko"},ledger=ledger)
    env={"LLM_PROVIDER":"nasiko","NASIKO_ROUTER_BASE_URL":"https://router.example.test/v1","NASIKO_ROUTER_API_KEY":"nasiko-test",
         "NASIKO_ROUTER_MODEL":"gpt-5.4-mini","NASIKO_ROUTER_PRICES_REVIEWED":"true",
         "NASIKO_ROUTER_INPUT_USD_PER_MILLION":"1","NASIKO_ROUTER_OUTPUT_USD_PER_MILLION":"5"}
    instance=LLMService.from_env(env,ledger=ledger)
    assert instance.configured and instance.provider=="nasiko"
    assert instance.price.input_per_million==Decimal("1")
    assert not instance.status()["live_verified_in_this_process"]


def test_openai_custom_endpoint_and_unknown_pricing_model_rejected(tmp_path):
    ledger=BudgetLedger(tmp_path/"budget.sqlite3")
    with pytest.raises(ValueError):LLMService("openai",api_key="test",base_url="https://example.test/v1",ledger=ledger)
    with pytest.raises(ValueError):LLMService("openai",api_key="test",model="expensive-unknown-model",ledger=ledger)
    with pytest.raises(ValueError):LLMService("openai",api_key="test",max_output_tokens=5000,ledger=ledger)


def test_http_error_is_one_attempt_and_blocks_any_further_paid_request(tmp_path,sample):
    instance,calls=service(tmp_path,handler=lambda req:httpx.Response(500,json={"error":{"message":"private message must not escape"}}))
    with pytest.raises(ProviderOutcomeUnknown) as failure:instance.fit(*sample)
    assert "private" not in str(failure.value)
    assert len(calls)==1
    assert instance.ledger.status()["paid_calls_blocked"]
    with pytest.raises(RequestAlreadyAttempted):instance.fit(*sample)
    candidate,job=sample
    with pytest.raises(BudgetBlocked):instance.fit(candidate,{**job,"title":"Another role"})
    assert len(calls)==1


def test_missing_usage_retains_reservation(tmp_path,sample):
    instance,calls=service(tmp_path,body=response_body(usage=False))
    with pytest.raises(ProviderOutcomeUnknown):instance.fit(*sample)
    status=instance.ledger.status()
    assert status["outstanding_reserved_usd"]>0
    assert status["accounted_spend_usd"]==0
    assert status["unresolved_requests"][0]["error_type"]=="MissingUsage"


@pytest.mark.parametrize("invalid",["schema","evidence","truncated"])
def test_invalid_output_is_charged_but_never_cached_or_retried(tmp_path,sample,invalid):
    output=fit_output()
    if invalid=="schema":output["score"]=150
    if invalid=="evidence":output["required_matches"][0]["evidence_id"]="invented"
    instance,calls=service(tmp_path,body=response_body(output,finish="length" if invalid=="truncated" else "stop"))
    with pytest.raises(StructuredOutputError):instance.fit(*sample)
    assert instance.ledger.status()["accounted_spend_usd"]==0.000975
    assert not instance.ledger.status()["paid_calls_blocked"]
    assert instance.ledger.attempts()[0]["state"]=="INVALID"
    with pytest.raises(RequestAlreadyAttempted):instance.fit(*sample)
    assert len(calls)==1


def test_usage_over_output_cap_blocks_and_never_refunds(tmp_path,sample):
    body=response_body()
    body["usage"]["completion_tokens"]=901
    instance,calls=service(tmp_path,body=body)
    with pytest.raises(ProviderOutcomeUnknown):instance.fit(*sample)
    assert instance.ledger.status()["paid_calls_blocked"]
    assert instance.ledger.status()["outstanding_reserved_usd"]>0


def test_unexpected_model_cannot_be_accounted_at_cheaper_reviewed_price(tmp_path,sample):
    body=response_body()
    body["model"]="unexpected-expensive-fallback"
    instance,calls=service(tmp_path,body=body)
    with pytest.raises(ProviderOutcomeUnknown):instance.fit(*sample)
    assert instance.ledger.status()["paid_calls_blocked"]
    assert instance.ledger.status()["unresolved_requests"][0]["error_type"]=="UnexpectedPricedModel"


def test_input_and_operational_cap_rejected_before_network(tmp_path,sample):
    instance,calls=service(tmp_path,limit="0.0001")
    with pytest.raises(BudgetExceeded):instance.fit(*sample)
    assert not calls and instance.ledger.status()["attempt_count"]==0
    candidate,job=sample
    with pytest.raises(ValueError):instance.fit(candidate,{**job,"description":"x"*20_000})
    assert not calls


def test_parallel_model_calls_cannot_duplicate_unsettled_request(tmp_path,sample):
    entered,release=threading.Event(),threading.Event()
    def handler(request):
        entered.set()
        assert release.wait(5)
        return httpx.Response(200,json=response_body())
    instance,calls=service(tmp_path,handler=handler)
    with ThreadPoolExecutor(max_workers=2) as pool:
        first=pool.submit(instance.fit,*sample)
        assert entered.wait(5)
        with pytest.raises(RequestAlreadyAttempted):instance.fit(*sample)
        release.set()
        assert first.result()["mode"]=="LIVE"
    assert len(calls)==1


def test_strategy_cannot_override_deterministic_hold(tmp_path,sample):
    output={"strategy":"APPLY_FIRST","explanation":"Try anyway","evidence_ids":[],"warnings":[]}
    instance,calls=service(tmp_path,body=response_body(output))
    with pytest.raises(StructuredOutputError):instance.strategy(*sample,{"strategy":"HOLD","reasons":["Quota exhausted"]})
    assert len(calls)==1


def test_materials_reject_invented_claims_or_contacts(tmp_path,sample):
    candidate,job=sample
    output={"resume_claims":[{"evidence_id":"exp-api","text":"Invented achievement"}],"contact_id":None,
            "outreach_subject":None,"outreach_body":None,"notes":[]}
    instance,calls=service(tmp_path,body=response_body(output))
    with pytest.raises(StructuredOutputError):instance.materials(candidate,job)
    assert len(calls)==1


def test_offline_materials_use_exact_claims_and_omit_unknown_contact(tmp_path,sample):
    candidate,job=sample
    instance=LLMService("offline",ledger=BudgetLedger(tmp_path/"budget.sqlite3"))
    result=instance.materials(candidate,job)["data"]
    facts={e["id"]:e["claim"] for e in candidate["evidence"]}
    assert all(facts[c["evidence_id"]]==c["text"] for c in result["resume_claims"])
    assert result["contact_id"] is None and result["outreach_body"] is None


def test_injected_sdk_client_with_retries_rejected(tmp_path):
    sdk=OpenAI(api_key="test-only",max_retries=2,http_client=httpx.Client(transport=httpx.MockTransport(lambda req:httpx.Response(500))))
    with pytest.raises(ValueError,match="retries"):
        LLMService("openai",api_key="test-only",ledger=BudgetLedger(tmp_path/"budget.sqlite3"),client=sdk)
    sdk.close()


def test_injected_sdk_cannot_redirect_direct_provider_to_another_endpoint(tmp_path):
    sdk=OpenAI(api_key="test-only",base_url="https://router.example.test/v1",max_retries=0,
               http_client=httpx.Client(transport=httpx.MockTransport(lambda req:httpx.Response(500))))
    with pytest.raises(ValueError,match="endpoint"):
        LLMService("openai",api_key="test-only",ledger=BudgetLedger(tmp_path/"budget.sqlite3"),client=sdk)
    sdk.close()
