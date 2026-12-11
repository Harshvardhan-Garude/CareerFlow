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
    gmail_v2_check = _check('gmail-v2-live')
    connector_check = _check('gmail-connector')
    current_model = values.get('CAREERFLOW_OPENAI_MODEL', DEFAULT_MODEL)
    openai_verified = (bool(values.get('CAREERFLOW_OPENAI_API_KEY')) and openai_check.get('verified') is True
                       and openai_check.get('model') == current_model)
    firecrawl_verified = all(firecrawl_check.get('checks', {}).get(op, {}).get('verified') is True
                            for op in ('scrape', 'search'))
    gmail_verified = gmail_check.get('connected') is True and gmail.get('authenticated_token_configured') is True
    gateway_configured = all(values.get(k) for k in ('MCP_GATEWAY_URL', 'MCP_GATEWAY_TOKEN'))
    router_configured = all(values.get(k) for k in ('NASIKO_ROUTER_BASE_URL', 'NASIKO_ROUTER_API_KEY', 'NASIKO_ROUTER_MODEL'))
    nasiko_check = _check('nasiko-live')
    nasiko_deployed = nasiko_check.get('deployment_verified') is True
    nasiko_tools = all(nasiko_check.get('checks', {}).get(operation, {}).get('verified') is True for operation in ('search', 'scrape'))
    return {
        'llm_provider': {**llm_status, 'description': 'Guarded V2 fit, strategy and materials generation. Application restrictions, approval and duplicate prevention remain deterministic.'},
        'openai': {'mode': 'VERIFIED_PREVIOUSLY' if openai_verified else 'CONFIGURED' if values.get('CAREERFLOW_OPENAI_API_KEY') else 'UNAVAILABLE',
                   'configured': bool(values.get('CAREERFLOW_OPENAI_API_KEY')), 'model': values.get('CAREERFLOW_OPENAI_MODEL', DEFAULT_MODEL),
                   'last_synthetic_verification': openai_check.get('checked_at'), 'pricing_source': PRICING_SOURCE,
                   'description': 'Direct official OpenAI API, separate credentials and persistent spending ledger.'},
        'firecrawl': {'mode': 'VERIFIED_PREVIOUSLY' if firecrawl_verified and retrieval.get('provider') == 'firecrawl-direct' else 'CONFIGURED' if retrieval.get('configured') else 'UNAVAILABLE',
                      **retrieval, 'last_direct_verification': firecrawl_check.get('checked_at'),
                      'direct_route_previously_verified': firecrawl_verified,
                      'description': 'Direct Firecrawl powers independent discovery and public policy research. Hosted Nasiko research is configured and verified separately.'},
        'nasiko': {'mode': 'LIVE_VERIFIED' if nasiko_deployed and nasiko_tools else 'DEPLOYED_UNVERIFIED' if nasiko_deployed else 'CONFIGURED_UNVERIFIED' if gateway_configured or router_configured else 'UNAVAILABLE',
                   'router_configured': router_configured, 'gateway_configured': gateway_configured,
                   'hosted_agent': 'careerflow-research', 'model_free': True,
                   'hosted_agent_verified': nasiko_deployed,
                   'hosted_capabilities_verified': nasiko_check.get('capabilities_verified') is True,
                   'hosted_tools_verified': nasiko_tools,
                   'hosted_sessions_verified': nasiko_check.get('sessions_verified') is True,
                   'hosted_traces_verified': nasiko_check.get('traces_verified') is True,
                   'durable_discovery_verified': nasiko_check.get('durable_discovery_verified') is True,
                   'last_hosted_verification': nasiko_check.get('checked_at'),
                   'remaining_capacity': None,
                   'description': 'Separate authenticated CLI invokes the isolated hosted public researcher. Only Firecrawl search/scrape are permitted; each call forwards the real inbound trace. Direct OpenAI and scheduled direct Firecrawl remain separate.'},
        'gmail': {'mode': 'LIVE_VERIFIED' if gmail_verified else 'AUTHORIZATION_REQUIRED' if gmail.get('oauth_client_configured') else 'UNAVAILABLE',
                  'oauth_client_configured': gmail.get('oauth_client_configured', False),
                  'authenticated_token_configured': gmail.get('authenticated_token_configured', False),
                  'last_profile_verification': gmail_check.get('checked_at'),
                  'alert_discovery_verified': gmail_v2_check.get('linkedin', {}).get('workflow') == 'COMPLETED',
                  'response_ingestion_verified': gmail_v2_check.get('responses', {}).get('workflow') == 'COMPLETED',
                  'last_alert_discovery': gmail_v2_check.get('linkedin', {}).get('metadata', {}).get('last_poll_at'),
                  'last_response_ingestion': gmail_v2_check.get('responses', {}).get('metadata', {}).get('checked_at'),
                  'codex_connector_verified_separately': connector_check.get('connected') is True,
                  'error_code': gmail.get('error_code'),
                  'description': 'Read-only local OAuth supports scoped job alerts and application responses. Raw messages remain local; ambiguous matches require review. No email is sent.'},
        'private_resume': {'mode': 'LOCAL', 'present': _path(values.get('CAREERFLOW_RESUME_PATH', '.local/private/resume/master.tex')).is_file(),
                           'description': 'Private LaTeX source retained locally; never included in synthetic verification.'},
    }
