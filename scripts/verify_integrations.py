"""Individually verify integrations without private candidate data or mailbox reads.

Default: local configuration inspection only. --live explicitly permits the named
provider's small verification. OpenAI uses a fixed synthetic payload and a shared
persistent ledger/cache; rerunning the same smoke test does not regenerate it.
"""
from __future__ import annotations

import argparse
import asyncio
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from dotenv import dotenv_values
from careerflow.gmail_readonly import GmailReadOnly
from careerflow.integration_status import integration_status
from careerflow.llm import LLMService
from careerflow.retrieval import RetrievalClient, RetrievalConfig, RetrievalError

SYNTHETIC_CANDIDATE = {
    'id': 'smoke-candidate-v1', 'name': 'Alex Demo', 'mode': 'FIXTURE', 'seniority': 'mid',
    'skills': ['Python'], 'evidence': [{'id': 'synthetic-python-1', 'verified': True,
        'claim': 'Built a Python task tracker as a synthetic demonstration project.', 'skills': ['Python']}]}
SYNTHETIC_JOB = {'id': 'smoke-job-v1', 'company_id': 'example', 'title': 'Python Developer',
    'description': 'A fictional role requiring Python. No real application exists.',
    'requirements': ['Python'], 'preferred': [], 'seniority': 'mid', 'mode': 'FIXTURE'}


def stamp():
    return datetime.now(timezone.utc).isoformat()


def save(name, result):
    directory = ROOT / '.local/integration-checks'
    directory.mkdir(parents=True, exist_ok=True)
    (directory / (name + '.json')).write_text(json.dumps(result, indent=2), encoding='utf-8')


def openai_smoke(env):
    settings = {**env, 'CAREERFLOW_LLM_PROVIDER': 'openai', 'CAREERFLOW_LLM_MAX_OUTPUT_TOKENS': '400'}
    report = {'provider': 'openai-direct', 'checked_at': stamp(), 'synthetic_only': True, 'verified': False}
    first = LLMService.from_env(settings)
    try:
        model = first._get_client().models.retrieve(first.model)  # Capability check; no generation tokens.
        report['model_available'] = model.id == first.model
        if not report['model_available']:
            return report
        result = first.fit(SYNTHETIC_CANDIDATE, SYNTHETIC_JOB)
        before = first.ledger.status()['attempt_count']
        report.update(verified=True, schema_validated=True, model=result['model'], usage=result['usage'],
                      incremental_cost_usd=result['cost_usd'], cache_hit=result['cache_hit'],
                      accounted_request_cost_usd=result.get('accounted_request_cost_usd', result['cost_usd']))
        first.close()
        restarted = LLMService.from_env(settings)
        try:
            cached = restarted.fit(SYNTHETIC_CANDIDATE, SYNTHETIC_JOB)
            report['restart_cache_verified'] = cached['cache_hit'] and restarted.ledger.status()['attempt_count'] == before
            report['budget'] = restarted.ledger.status()
        finally:
            restarted.close()
    except Exception as exc:
        report.update(verified=False, error_type=type(exc).__name__, budget=first.ledger.status())
    finally:
        first.close()
    return report


async def retrieval_probe(env, route):
    configuration = RetrievalConfig.from_env({**env, 'CAREERFLOW_RETRIEVAL_MODE': route})
    client = RetrievalClient(configuration)
    result = await client.health_check()
    result.update(checked_at=stamp(), synthetic_or_public_input_only=True)
    if route == 'direct' and result.get('verified') and result.get('credits_available') is True:
        result['checks'] = {}
        for operation in ('scrape', 'search'):
            try:
                response = await client.scrape('https://example.com') if operation == 'scrape' else await client.search('site:example.com Example Domain', limit=1)
                result['checks'][operation] = {'verified': True, 'documents': len(response['documents']),
                    'nonempty_content': any(d.get('markdown') or d.get('description') or d.get('title') for d in response['documents']),
                    'duration_ms': response['duration_ms']}
            except RetrievalError as exc:
                result['checks'][operation] = {'verified': False, 'error_code': exc.code, 'http_status': exc.http_status}
                break
    # Gateway listing is never mislabeled a successful scrape. Real calls need an
    # inbound authorized A2A trace; this standalone probe never invents one.
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--provider', choices=('all', 'openai', 'firecrawl', 'gateway', 'gmail'), default='all')
    parser.add_argument('--live', action='store_true')
    args = parser.parse_args(argv)
    env = {**dotenv_values(ROOT / '.env'), **os.environ}
    if not args.live:
        print(json.dumps(integration_status(env), indent=2))
        return 0
    providers = ('openai', 'firecrawl', 'gateway', 'gmail') if args.provider == 'all' else (args.provider,)
    reports = {}
    for provider in providers:
        try:
            if provider == 'openai':
                result = openai_smoke(env)
            elif provider in ('firecrawl', 'gateway'):
                result = asyncio.run(retrieval_probe(env, 'direct' if provider == 'firecrawl' else 'gateway'))
            else:
                def path(value):
                    p = Path(value)
                    return p if p.is_absolute() else ROOT / p
                connector = GmailReadOnly(path(env.get('GMAIL_CLIENT_SECRET_PATH', '.local/private/gmail/client_secret.json')),
                    private_dir=ROOT / '.local/private/gmail', token_file=path(env.get('GMAIL_TOKEN_PATH', '.local/private/gmail/token.json')))
                result = {**connector.probe(), 'checked_at': stamp(), 'provider': 'gmail-local-oauth'}
        except Exception as exc:
            result = {'provider': provider, 'checked_at': stamp(), 'verified': False,
                      'error_type': type(exc).__name__, 'error_code': getattr(exc, 'code', None)}
        save(provider + '-live', result)
        reports[provider] = result
    print(json.dumps(reports, indent=2))
    return 0 if all(r.get('verified') is True or r.get('connected') is True for r in reports.values()) else 2


if __name__ == '__main__':
    raise SystemExit(main())
