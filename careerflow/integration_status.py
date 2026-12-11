"""Metadata-only integration status. Reading status never invokes a remote service."""
from __future__ import annotations

import json
import os
from pathlib import Path

from .gmail_readonly import GmailReadOnly, OAuthSetupError
from .llm import LLMService, DEFAULT_MODEL, PRICING_SOURCE
from .retrieval import RetrievalClient, RetrievalConfig, RetrievalError

ROOT = Path(__file__).resolve().parents[1]
CHECKS = ROOT / '.local' / 'integration-checks'


def _check(name):
    path = CHECKS / (name + '.json')
    try:
        if path.stat().st_size > 65536:
            return {}
        value = json.loads(path.read_text(encoding='utf-8'))
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def _path(value):
    path = Path(value)
    return path if path.is_absolute() else ROOT / path


def integration_status(env=None):
    values = os.environ if env is None else env
    try:
        llm = LLMService.from_env(values)
        llm_status = llm.status()
        llm.close()
    except (ValueError, RuntimeError):
        llm_status = {'provider': values.get('CAREERFLOW_LLM_PROVIDER', 'offline'),
                      'mode': 'UNAVAILABLE', 'configured': False,
                      'description': 'Invalid configuration; paid calls are disabled.'}
    try:
        retrieval = RetrievalClient(RetrievalConfig.from_env(values)).status()
    except RetrievalError:
        retrieval = {'provider': 'unavailable', 'configured': False, 'status': 'invalid_configuration'}
    try:
        gmail = GmailReadOnly(_path(values.get('GMAIL_CLIENT_SECRET_PATH', '.local/private/gmail/client_secret.json')),
            private_dir=ROOT / '.local/private/gmail',
            token_file=_path(values.get('GMAIL_TOKEN_PATH', '.local/private/gmail/token.json'))).inspect()
    except OAuthSetupError:
        gmail = {'oauth_client_configured': False, 'authenticated_token_configured': False,
                 'error_code': 'INVALID_PRIVATE_CONFIGURATION'}
    openai_check = _check('openai-live')
    firecrawl_check = _check('firecrawl-live')
    gmail_check = _check('gmail-live')
    connector_check = _check('gmail-connector')
    current_model = values.get('CAREERFLOW_OPENAI_MODEL', DEFAULT_MODEL)
    openai_verified = (bool(values.get('CAREERFLOW_OPENAI_API_KEY')) and openai_check.get('verified') is True
                       and openai_check.get('model') == current_model)
    firecrawl_verified = all(firecrawl_check.get('checks', {}).get(op, {}).get('verified') is True
                            for op in ('scrape', 'search'))
    gmail_verified = gmail_check.get('connected') is True and gmail.get('authenticated_token_configured') is True
    gateway_configured = all(values.get(k) for k in ('MCP_GATEWAY_URL', 'MCP_GATEWAY_TOKEN'))
    router_configured = all(values.get(k) for k in ('NASIKO_ROUTER_BASE_URL', 'NASIKO_ROUTER_API_KEY', 'NASIKO_ROUTER_MODEL'))
    return {
        'llm_provider': {**llm_status, 'description': 'Optional guarded suggestions; the application lifecycle still uses deterministic assessment.'},
        'openai': {'mode': 'VERIFIED_PREVIOUSLY' if openai_verified else 'CONFIGURED' if values.get('CAREERFLOW_OPENAI_API_KEY') else 'UNAVAILABLE',
                   'configured': bool(values.get('CAREERFLOW_OPENAI_API_KEY')), 'model': values.get('CAREERFLOW_OPENAI_MODEL', DEFAULT_MODEL),
                   'last_synthetic_verification': openai_check.get('checked_at'), 'pricing_source': PRICING_SOURCE,
                   'description': 'Direct official OpenAI API, separate credentials and persistent spending ledger.'},
        'firecrawl': {'mode': 'VERIFIED_PREVIOUSLY' if firecrawl_verified and retrieval.get('provider') == 'firecrawl-direct' else 'CONFIGURED' if retrieval.get('configured') else 'UNAVAILABLE',
                      **retrieval, 'last_direct_verification': firecrawl_check.get('checked_at'),
                      'direct_route_previously_verified': firecrawl_verified,
                      'description': 'Gateway preferred when configured; direct Firecrawl is a separately verified route.'},
        'nasiko': {'mode': 'CONFIGURED_UNVERIFIED' if gateway_configured or router_configured else 'UNAVAILABLE',
                   'router_configured': router_configured, 'gateway_configured': gateway_configured,
                   'hosted_agent_verified': False, 'hosted_traces_verified': False,
                   'description': 'Gateway calls require a real inbound authorized trace. Direct OpenAI does not establish Nasiko integration.'},
        'gmail': {'mode': 'LIVE_VERIFIED' if gmail_verified else 'AUTHORIZATION_REQUIRED' if gmail.get('oauth_client_configured') else 'UNAVAILABLE',
                  'oauth_client_configured': gmail.get('oauth_client_configured', False),
                  'authenticated_token_configured': gmail.get('authenticated_token_configured', False),
                  'last_profile_verification': gmail_check.get('checked_at'),
                  'codex_connector_verified_separately': connector_check.get('connected') is True,
                  'error_code': gmail.get('error_code'),
                  'description': 'Read-only local OAuth. Profile connectivity only; no email contents read or messages sent.'},
        'private_resume': {'mode': 'LOCAL', 'present': _path(values.get('CAREERFLOW_RESUME_PATH', '.local/private/resume/master.tex')).is_file(),
                           'description': 'Private LaTeX source retained locally; never included in synthetic verification.'},
    }
