"""V2 structured extensions stay inside the existing global budget guard."""
import json

import httpx
from openai import OpenAI
import pytest
from pydantic import create_model
from typing import Literal

from careerflow.llm import LLMService, StructuredOutputError, StrategyResult
from careerflow.llm_budget import BudgetLedger


def model(tmp_path, output):
    calls = []
    def respond(request):
        calls.append(json.loads(request.content))
        return httpx.Response(200, json={"id": "chatcmpl-v2-mock", "object": "chat.completion", "created": 1,
            "model": "gpt-5.4-mini", "choices": [{"index": 0, "message": {"role": "assistant", "content": json.dumps(output)}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 200, "completion_tokens": 100, "total_tokens": 300}})
    client = OpenAI(api_key="mock-key", max_retries=0, http_client=httpx.Client(transport=httpx.MockTransport(respond)))
    return LLMService("openai", api_key="mock-key", client=client, ledger=BudgetLedger(tmp_path/"mock.sqlite3")), calls


def test_full_jd_qualification_excerpts_are_verified_and_cached(tmp_path):
    output = {"score": 90, "required_matches": [{"requirement": "Python", "evidence_id": "e1", "explanation": "Verified API work"}],
              "preferred_matches": [], "missing_qualifications": [], "seniority_alignment": "ALIGNED", "summary": "Supported backend evidence",
              "required_qualifications": [{"qualification": "Python", "source_excerpt": "Required: Python"}], "preferred_qualifications": []}
    instance, calls = model(tmp_path, output)
    payload = {"candidate": {"evidence": [{"id": "e1", "claim": "Built Python APIs", "verified": True}]},
               "job": {"description": "Required: Python. This complete description includes its final sentence."}}
    first = instance.structured("fit_v2", payload)
    second = instance.structured("fit_v2", payload)
    assert first["mode"] == "LIVE" and second["cache_hit"] and len(calls) == 1
    assert "final sentence" in calls[0]["messages"][1]["content"]
    assert "tools" not in calls[0] and calls[0]["reasoning_effort"] == "none"


def test_invented_qualification_excerpt_is_accounted_but_rejected(tmp_path):
    output = {"score": 90, "required_matches": [], "preferred_matches": [], "missing_qualifications": [], "seniority_alignment": "UNKNOWN", "summary": "Summary",
              "required_qualifications": [{"qualification": "C++", "source_excerpt": "Required: C++"}], "preferred_qualifications": []}
    instance, calls = model(tmp_path, output)
    with pytest.raises(StructuredOutputError):
        instance.structured("fit_v2", {"job": {"description": "Required: Python"}})
    assert len(calls) == 1 and instance.ledger.status()["accounted_spend_usd"] > 0


def test_policy_numeric_claim_requires_exact_excerpt(tmp_path):
    instance, calls = model(tmp_path, {"rules": [{"rule": "application_limit", "value": 3, "source_excerpt": "Apply to 3 jobs"}], "uncertainty": []})
    result = instance.structured("policy_extract", {"source_text": "Apply to 3 jobs in this period."})
    assert result["data"]["rules"][0]["value"] == 3
    assert "status" not in result["data"]  # No model-generated VERIFIED flag.
    assert len(calls) == 1


def test_policy_hallucinated_value_rejected(tmp_path):
    instance, _ = model(tmp_path, {"rules": [{"rule": "reapply_days", "value": 90, "source_excerpt": "You may apply again."}], "uncertainty": []})
    with pytest.raises(StructuredOutputError):
        instance.structured("policy_extract", {"source_text": "You may apply again."})


def test_outreach_selects_verified_evidence_without_invented_recipient(tmp_path):
    instance, _ = model(tmp_path, {"drafts": [{"kind": "recruiter", "evidence_ids": ["e1"], "contact_id": None}], "notes": []})
    result = instance.structured("outreach", {"candidate": {"evidence": [{"id": "e1", "claim": "Built APIs", "verified": True}]}, "contacts": []})
    assert result["data"]["drafts"][0]["contact_id"] is None


def test_outreach_cannot_use_unknown_contact_or_evidence(tmp_path):
    instance, _ = model(tmp_path, {"drafts": [{"kind": "referral", "evidence_ids": ["invented"], "contact_id": "made-up-person"}], "notes": []})
    with pytest.raises(StructuredOutputError):
        instance.structured("outreach", {"candidate": {"evidence": []}, "contacts": []})
    assert instance.ledger.attempts()[0]["error_type"] == "EvidenceValidation"


def test_schema_failure_diagnostics_contain_no_model_output(tmp_path):
    instance, _ = model(tmp_path, {"private_model_output": "must not enter usage diagnostics"})
    with pytest.raises(StructuredOutputError):
        instance.structured("fit_v2", {"job": {"description": "Required Python"}})
    attempts = instance.ledger.attempts()
    assert attempts[0]["error_type"] == "SchemaValidation"
    assert "private_model_output" not in json.dumps(attempts)


def test_v2_narrowed_strategy_schema_is_sent_and_validated(tmp_path):
    output = {"strategy": "NEEDS_REVIEW", "explanation": "Unknown policy requires review.", "evidence_ids": [], "warnings": []}
    instance, calls = model(tmp_path, output)
    schema = create_model("V2ConstrainedStrategyResult", __base__=StrategyResult, strategy=(Literal["NEEDS_REVIEW"], ...))
    result = instance.structured("strategy", {"deterministic_evaluation": {"strategy": "NEEDS_REVIEW"}}, schema=schema)
    assert result["data"]["strategy"] == "NEEDS_REVIEW"
    prop = calls[0]["response_format"]["json_schema"]["schema"]["properties"]["strategy"]
    assert prop["const"] == "NEEDS_REVIEW"


@pytest.mark.parametrize("output,expected", [
    ({"strategy": "APPLY_FIRST", "explanation": "Override", "evidence_ids": [], "warnings": []}, "DeterministicConstraint"),
    ({"strategy": "NEEDS_REVIEW", "explanation": "Review", "evidence_ids": ["made-up"], "warnings": []}, "UnknownEvidence"),
])
def test_strategy_validation_diagnostic_distinguishes_safe_failure_classes(tmp_path, output, expected):
    instance, _ = model(tmp_path, output)
    with pytest.raises(StructuredOutputError):
        instance.structured("strategy", {"deterministic_evaluation": {"strategy": "NEEDS_REVIEW"}, "candidate": {"evidence": []}})
    assert instance.ledger.attempts()[0]["error_type"] == expected
