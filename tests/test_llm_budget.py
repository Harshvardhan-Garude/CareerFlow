from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
import hashlib
import os
from pathlib import Path
import subprocess
import sys

import pytest

from careerflow.llm_budget import BudgetBlocked, BudgetExceeded, BudgetLedger, RequestAlreadyAttempted, default_ledger_path


def key(value):
    return hashlib.sha256(value.encode()).hexdigest()


def reserve(ledger,value="one",cost="0.02"):
    return ledger.reserve(key(value),operation="fit",provider="openai",model="gpt-5.4-mini",
                          amount_usd=cost,input_bound=10000,output_cap=900)


def test_hard_cap_and_operational_budget_are_not_reset_by_new_instance(tmp_path):
    path=tmp_path/"budget.sqlite3"
    ledger=BudgetLedger(path,operational_limit_usd="0.03")
    reservation=reserve(ledger)
    ledger.settle(reservation["request_id"],cost_usd="0.02",input_tokens=100,output_tokens=100)
    reopened=BudgetLedger(path,operational_limit_usd="3.00")
    assert reopened.status()["operational_limit_usd"]==0.03
    assert reopened.status()["accounted_spend_usd"]==0.02
    with pytest.raises(BudgetExceeded):reserve(reopened,"two")
    with pytest.raises(ValueError):BudgetLedger(tmp_path/"too-high",operational_limit_usd="3.01")


@pytest.mark.parametrize("value",["NaN","Infinity","-1","0"])
def test_invalid_budget_rejected(tmp_path,value):
    with pytest.raises(ValueError):BudgetLedger(tmp_path/"budget.sqlite3",operational_limit_usd=value)


def test_parallel_reservations_serialize_paid_requests(tmp_path):
    ledger=BudgetLedger(tmp_path/"budget.sqlite3")
    def attempt(n):
        try:return reserve(ledger,str(n))["request_id"]
        except BudgetBlocked:return None
    with ThreadPoolExecutor(max_workers=8) as pool:results=list(pool.map(attempt,range(16)))
    assert sum(value is not None for value in results)==1
    status=ledger.status()
    assert status["committed_ceiling_usd"]==0.02
    assert status["committed_ceiling_usd"]<=status["operational_limit_usd"]<=status["hard_limit_usd"]==3
    assert status["attempt_count"]==1


def test_orphan_reservation_survives_real_process_exit(tmp_path):
    path=tmp_path/"global-budget.sqlite3"
    code="from careerflow.llm_budget import BudgetLedger; import os; l=BudgetLedger(os.environ['TEST_LEDGER']); l.reserve('a'*64,operation='fit',provider='openai',model='gpt-5.4-mini',amount_usd='0.02',input_bound=10000,output_cap=900); os._exit(77)"
    result=subprocess.run([sys.executable,"-c",code],cwd=Path(__file__).resolve().parents[1],env={**os.environ,"TEST_LEDGER":str(path)},capture_output=True)
    assert result.returncode==77
    restarted=BudgetLedger(path)
    assert restarted.status()["paid_calls_blocked"]
    with pytest.raises(BudgetBlocked):reserve(restarted,"different")
    assert restarted.status()["outstanding_reserved_usd"]==0.02


def test_unknown_outcome_never_releases_without_explicit_reconciliation(tmp_path):
    ledger=BudgetLedger(tmp_path/"budget.sqlite3")
    identity=reserve(ledger)["request_id"]
    ledger.unknown(identity,"TimeoutError")
    assert ledger.status()["unresolved_requests"][0]["state"]=="UNKNOWN"
    with pytest.raises(RequestAlreadyAttempted):reserve(ledger)
    with pytest.raises(BudgetBlocked):reserve(ledger,"other")
    ledger.reconcile(identity,confirmed_cost_usd="0.015",evidence_reference="billing-record-123")
    assert not ledger.status()["paid_calls_blocked"]
    assert ledger.status()["accounted_spend_usd"]==0.015
    with pytest.raises(RequestAlreadyAttempted):reserve(ledger)
    assert reserve(ledger,"other")["request_id"]!=identity


def test_reconciliation_cannot_claim_more_than_reserved(tmp_path):
    ledger=BudgetLedger(tmp_path/"budget.sqlite3")
    identity=reserve(ledger)["request_id"]
    with pytest.raises(BudgetBlocked):ledger.reconcile(identity,confirmed_cost_usd="0.021",evidence_reference="billing-record-123")
    assert ledger.status()["outstanding_reserved_usd"]==0.02


def test_cache_transaction_settlement_and_safe_metadata(tmp_path):
    ledger=BudgetLedger(tmp_path/"budget.sqlite3")
    identity=reserve(ledger)["request_id"]
    result={"data":{"private_result":"not a log"}}
    ledger.settle(identity,cost_usd="0.005",input_tokens=500,output_tokens=100,result=result)
    assert ledger.cached(key("one"))==result
    assert reserve(ledger)=={"cached":result}
    assert "private_result" not in str(ledger.attempts())
    assert "private_result" not in str(ledger.status())
    assert ledger.status()["outstanding_reserved_usd"]==0


def test_invalid_output_accounts_cost_without_cache_or_retry(tmp_path):
    ledger=BudgetLedger(tmp_path/"budget.sqlite3")
    identity=reserve(ledger)["request_id"]
    ledger.settle(identity,cost_usd="0.006",input_tokens=100,output_tokens=100,invalid=True)
    assert ledger.status()["accounted_spend_usd"]==0.006
    assert ledger.cached(key("one")) is None
    with pytest.raises(RequestAlreadyAttempted):reserve(ledger)


def test_default_budget_scope_is_independent_of_data_directory(monkeypatch):
    original=default_ledger_path()
    monkeypatch.setenv("CAREERFLOW_DATA_DIR","some-new-run")
    assert default_ledger_path()==original
    monkeypatch.setenv("CAREERFLOW_DATA_DIR","another-run")
    assert default_ledger_path()==original
    assert original.name=="llm-budget.sqlite3"


def test_per_request_ceiling_and_raw_prompt_rejected(tmp_path):
    ledger=BudgetLedger(tmp_path/"budget.sqlite3")
    with pytest.raises(BudgetExceeded):reserve(ledger,cost="0.051")
    with pytest.raises(ValueError):ledger.reserve("raw prompt",operation="fit",provider="openai",model="gpt-5.4-mini",amount_usd="0.01",input_bound=100,output_cap=100)
