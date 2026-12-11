import importlib.util
import json
from pathlib import Path
import zipfile
import asyncio
import subprocess
import pytest

from fastapi.testclient import TestClient

from careerflow.retrieval import RetrievalError, RetrievalClient, RetrievalConfig
from careerflow.nasiko_research import NasikoResearchClient
from careerflow.v2_discovery import V2Discovery


ROOT = Path(__file__).resolve().parents[1]


def load(path, name):
    spec=importlib.util.spec_from_file_location(name,path)
    module=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def app_module(monkeypatch):
    monkeypatch.delenv('OTEL_EXPORTER_OTLP_ENDPOINT',raising=False)
    return load(ROOT/'deploy/nasiko_research/src/app.py','research_app_test')


def payload(value):
    return {'jsonrpc':'2.0','id':'request1','method':'message/send','params':{'message':{
        'messageId':'message1','role':'user','parts':[{'text':json.dumps(value)}]}}}


def test_package_contains_only_explicit_public_files(tmp_path):
    package=load(ROOT/'deploy/nasiko_research/build_package.py','research_package_test')
    output=tmp_path/'research.zip'
    result=package.build(output)
    with zipfile.ZipFile(output) as archive:
        assert set(archive.namelist())==set(package.ALLOWLIST)
        assert len(archive.namelist())==7
        for name in archive.namelist():
            assert not any(part in name for part in ('.env','private','gmail','resume','llm_budget','sqlite'))
    assert result['private_files_included'] is False and result['model_code_included'] is False


def test_agent_contract_and_no_private_health_data(monkeypatch):
    module=app_module(monkeypatch)
    with TestClient(module.app) as client:
        card=client.get('/.well-known/agent-card.json').json()
        assert card['name']=='careerflow-research' and card['protocolVersion']=='1.0'
        assert client.get('/jsonrpc').json()['model_free'] is True
        assert client.get('/health').json()['private_data_access'] is False


def test_search_forwards_exact_current_traceparent_and_correlation(monkeypatch):
    module=app_module(monkeypatch)
    seen=[]
    class Fake:
        async def search(self,query,limit,traceparent):
            seen.append((query,limit,traceparent))
            return {'documents':[{'url':'https://example.com','title':'Example'}],'provider':'nasiko-mcp'}
    monkeypatch.setattr(module,'client_factory',lambda:Fake())
    with TestClient(module.app) as client:
        for trace in ('00-'+'1'*32+'-'+'2'*16+'-01','00-'+'3'*32+'-'+'4'*16+'-01'):
            response=client.post('/jsonrpc',headers={'traceparent':trace},json=payload({'operation':'search','query':'site:example.com','limit':1,'workflow_id':'cf-v2-test'}))
            task=response.json()['result']['task']
            assert task['status']['state']=='completed'
            data=json.loads(task['artifacts'][0]['parts'][0]['text'])
            assert data['model_calls']==0 and data['correlation']['workflow_id']=='cf-v2-test'
    assert seen[0][2]!=seen[1][2]


def test_missing_flow_or_approval_never_uses_direct_fallback(monkeypatch):
    module=app_module(monkeypatch)
    class Fake:
        async def scrape(self,url,traceparent):
            assert traceparent is None
            raise RetrievalError('authorized_traceparent_required')
    monkeypatch.setattr(module,'client_factory',lambda:Fake())
    with TestClient(module.app) as client:
        response=client.post('/jsonrpc',json=payload({'operation':'scrape','url':'https://example.com'})).json()
    assert response['result']['task']['status']['state']=='auth-required'


def test_unapproved_operation_and_private_payload_keys_rejected(monkeypatch):
    module=app_module(monkeypatch)
    monkeypatch.setattr(module,'client_factory',lambda:(_ for _ in ()).throw(AssertionError('No provider calls')))
    with TestClient(module.app) as client:
        for value in ({'operation':'send_email'}, {'operation':'search','query':'jobs','resume':'private'}):
            response=client.post('/jsonrpc',json=payload(value)).json()
            assert response['error']['code']==-32602


def test_hosted_factory_forces_gateway_and_does_not_read_direct_credentials(monkeypatch):
    module=app_module(monkeypatch)
    monkeypatch.setenv('MCP_GATEWAY_URL','https://gateway.example.test/api/mcp')
    monkeypatch.setenv('MCP_GATEWAY_TOKEN','gateway-test')
    monkeypatch.setenv('FIRECRAWL_API_KEY','direct-must-not-be-used')
    monkeypatch.setenv('OPENAI_API_KEY','model-must-not-be-used')
    client=module.client_factory()
    assert client.provider=='nasiko-mcp'
    assert client._config.firecrawl_api_key==''


def test_a2a_streaming_method_returns_completed_event(monkeypatch):
    module=app_module(monkeypatch)
    class Fake:
        async def health_check(self): return {'verified':True,'tool_execution_verified':False}
    monkeypatch.setattr(module,'client_factory',lambda:Fake())
    envelope=payload({'operation':'capabilities'})
    envelope['method']='message/stream'
    with TestClient(module.app) as client:
        response=client.post('/jsonrpc',json=envelope)
    assert response.headers['content-type'].startswith('text/event-stream')
    events=[json.loads(event.removeprefix('data: ').strip()) for event in response.text.strip().split('\n\n')]
    assert events[-1]['result']['statusUpdate']['status']['state']=='TASK_STATE_COMPLETED'
    assert json.loads(events[1]['result']['artifactUpdate']['artifact']['parts'][0]['text'])['model_calls']==0


def test_hosted_context_part_not_concatenated_into_public_request(monkeypatch):
    module=app_module(monkeypatch)
    request={'parts':[{'text':'CAREERFLOW_PUBLIC_REQUEST={"operation":"capabilities"}'},
                      {'text':'Context: echoed CAREERFLOW_PUBLIC_REQUEST={not the request}'}]}
    assert module.parse_input(request)=={'operation':'capabilities'}
    with pytest.raises(ValueError):
        module.parse_input({'parts':request['parts'][:1]*2})


def test_local_cli_adapter_returns_public_results_and_correlation_without_credentials(tmp_path,monkeypatch):
    monkeypatch.setenv('OPENAI_API_KEY','unrelated-secret')
    monkeypatch.setenv('FIRECRAWL_API_KEY','unrelated-secret')
    monkeypatch.setenv('DAPR_API_TOKEN','unrelated-secret')
    calls=[]
    data={'research':{'documents':[{'url':'https://example.com/jobs/123','title':'Engineer'}]},'model_calls':0,
          'nasiko':{'session_id':'ses_public','trace_id':'a'*32,'state':'completed','token':'must-not-return'}}
    def runner(args,**kwargs):
        calls.append(args)
        assert not any(key in kwargs['env'] for key in ('OPENAI_API_KEY','FIRECRAWL_API_KEY','DAPR_API_TOKEN'))
        return subprocess.CompletedProcess(args,0,'\x1b[2magent\x1b[0m\n'+json.dumps(data),'')
    client=NasikoResearchClient(cli_path='nasiko',runner=runner)
    discovery=V2Discovery(tmp_path,hosted_research=client)
    rows=asyncio.run(discovery.nasiko('site:example.com engineer',workflow_id='cf-v2-public',activity_id='discovery_search'))
    assert rows[0]['provider']=='nasiko' and rows[0]['verification_status']=='UNVERIFIED'
    assert rows[0]['nasiko']['trace_id']=='a'*32 and 'token' not in rows[0]['nasiko']
    assert 'CAREERFLOW_PUBLIC_REQUEST=' in calls[0][-1]
    assert rows[0]['correlation']['workflow_id']=='cf-v2-public'


@pytest.mark.parametrize('code,output',[(1,'secret diagnostic'),(0,'not a structured response')])
def test_local_cli_failure_never_falls_back_or_leaks_diagnostics(code,output):
    client=NasikoResearchClient(cli_path='nasiko',runner=lambda *a,**k:subprocess.CompletedProcess(a,code,output,'secret'))
    with pytest.raises(RetrievalError) as caught:
        asyncio.run(client.search('public job',limit=1))
    assert 'secret' not in str(caught.value)


def test_local_cli_rejects_private_network_url_and_extra_correlation():
    client=NasikoResearchClient(cli_path='nasiko',runner=lambda *a,**k:pytest.fail('Must not launch CLI'))
    with pytest.raises(RetrievalError):asyncio.run(client.scrape('http://127.0.0.1/private'))
    with pytest.raises(RetrievalError):asyncio.run(client.search('jobs',workflow_id='private words'))


def test_hosted_scrape_drops_email_and_token_query_parameters():
    def runner(args,**kwargs):
        request=json.loads(args[-1].split('=',1)[1])
        assert request['url']=='https://example.com/jobs?jobId=123'
        return subprocess.CompletedProcess(args,0,json.dumps({'research':{'documents':[]},'model_calls':0}), '')
    client=NasikoResearchClient(cli_path='nasiko',runner=runner)
    asyncio.run(client.scrape('https://example.com/jobs?jobId=123&email=private%40example.com&token=secret'))


def test_internal_gateway_http_requires_explicit_hosted_opt_in():
    for url in ('http://mcp-gateway:8000/api/mcp','http://server:8080/api/mcp','http://mcp-gateway.nasiko.svc.cluster.local/api/mcp'):
        with pytest.raises(RetrievalError):RetrievalClient(RetrievalConfig(mode='gateway',gateway_url=url,gateway_token='test'))
        assert RetrievalClient(RetrievalConfig(mode='gateway',gateway_url=url,gateway_token='test',allow_injected_internal_http=True)).provider=='nasiko-mcp'
    with pytest.raises(RetrievalError):
        RetrievalClient(RetrievalConfig(mode='gateway',gateway_url='http://public.example.com/api/mcp',gateway_token='test',allow_injected_internal_http=True))


def test_missing_stream_artifact_reads_exact_new_session_without_repeat_execution():
    calls=[]
    artifact={'research':{'verified':True},'model_calls':0,'nasiko':{'session_id':'ses_one'}}
    def runner(args,**kwargs):
        calls.append(args)
        if args[1]=='chat':return subprocess.CompletedProcess(args,0,'agent\n','session: ses_one — continue')
        assert args==['nasiko','history','ses_one']
        return subprocess.CompletedProcess(args,0,'[assistant] '+json.dumps(artifact),'')
    client=NasikoResearchClient(cli_path='nasiko',runner=runner)
    result=asyncio.run(client.health_check())
    assert result['verified'] is True and len(calls)==2
