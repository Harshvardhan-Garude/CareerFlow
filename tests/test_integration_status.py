import json

from careerflow import integration_status as module
from careerflow.llm_budget import BudgetLedger


def test_status_is_local_and_does_not_expose_provider_credentials(tmp_path, monkeypatch):
    monkeypatch.setattr(module, 'ROOT', tmp_path)
    monkeypatch.setattr(module, 'CHECKS', tmp_path / 'checks')
    real_factory = module.LLMService.from_env
    monkeypatch.setattr(module.LLMService, 'from_env', lambda env: real_factory(env, ledger=BudgetLedger(tmp_path / 'budget.sqlite3')))
    secret = 'private-test-credential-do-not-display'
    status = module.integration_status({'CAREERFLOW_OPENAI_API_KEY': secret, 'FIRECRAWL_API_KEY': secret})
    assert secret not in json.dumps(status)
    assert status['llm_provider']['provider'] == 'offline'
    assert status['openai']['mode'] == 'CONFIGURED'
    assert status['nasiko']['mode'] == 'UNAVAILABLE'
    assert status['gmail']['mode'] == 'UNAVAILABLE'
    assert status['llm_provider']['budget']['attempt_count'] == 0


def test_invalid_provider_configuration_never_falls_back(tmp_path, monkeypatch):
    monkeypatch.setattr(module, 'ROOT', tmp_path)
    monkeypatch.setattr(module, 'CHECKS', tmp_path / 'checks')
    status = module.integration_status({'CAREERFLOW_LLM_PROVIDER': 'nasiko', 'MCP_GATEWAY_TOKEN': 'partial'})
    assert status['llm_provider']['mode'] == 'UNAVAILABLE'
    assert not status['firecrawl']['configured']
    assert status['nasiko']['gateway_configured'] is False
