import asyncio
import json

import httpx
import pytest

from careerflow.retrieval import RetrievalClient, RetrievalConfig, RetrievalError
from careerflow.telemetry import LocalTelemetry


TRACE = "00-11111111111111111111111111111111-2222222222222222-01"
GATEWAY = "https://gateway.example.test/api/mcp"


def run(coro):
    return asyncio.run(coro)


def tool(name="connector__firecrawl_search", operation="search"):
    properties = {"query": {"type": "string"}, "limit": {"type": "integer"}} if operation == "search" else {
        "url": {"type": "string"}, "formats": {"type": "array"}}
    return {"name": name, "inputSchema": {"type": "object", "properties": properties,
                                          "required": ["query" if operation == "search" else "url"],
                                          "additionalProperties": False}}


def gateway_config(**overrides):
    return RetrievalConfig(gateway_url=GATEWAY, gateway_token="gateway-secret",
                           firecrawl_api_key="different-direct-secret", **overrides)


def rpc_response(request, result=None, error=None):
    body = json.loads(request.content)
    return httpx.Response(200, json={"jsonrpc": "2.0", "id": body["id"],
                                     **({"error": error} if error else {"result": result})})


def gateway_handler(calls, *, catalog=None, result=None, call_error=None):
    def respond(request):
        body = json.loads(request.content)
        calls.append(body)
        assert str(request.url) == GATEWAY
        assert request.headers["Authorization"] == "Bearer gateway-secret"
        assert "different-direct-secret" not in request.content.decode()
        method = body["method"]
        if method == "initialize":
            return rpc_response(request, {"protocolVersion": "2025-03-26", "capabilities": {"tools": {}}})
        if method == "tools/list":
            return rpc_response(request, {"tools": catalog if catalog is not None else [tool()]})
        assert method == "tools/call"
        assert request.headers["traceparent"] == TRACE
        return rpc_response(request, result if result is not None else {
            "content": [{"type": "text", "text": json.dumps({"success": True, "data": {"web": [
                {"url": "https://example.com/job", "title": "Engineer", "description": "Public vacancy"}]}})}],
            "isError": False}, call_error)
    return respond


def test_auto_prefers_gateway_and_uses_initialized_exact_advertised_tool():
    calls = []
    async def scenario():
        async with httpx.AsyncClient(transport=httpx.MockTransport(gateway_handler(calls))) as http:
            retrieval = RetrievalClient(gateway_config(), client=http)
            result = await retrieval.search("public role", limit=1, traceparent=TRACE)
            assert result["provider"] == "nasiko-mcp"
            assert result["documents"][0]["url"] == "https://example.com/job"
            assert result["untrusted_content"] is True
    run(scenario())
    assert [call["method"] for call in calls] == ["initialize", "tools/list", "tools/call"]
    assert calls[-1]["params"] == {"name": "connector__firecrawl_search", "arguments": {"query": "public role", "limit": 1}}


@pytest.mark.parametrize('returned_name', ['connector__firecrawl_search','connector__send_email'])
def test_search_mode_catalog_resolves_only_allowlisted_discovered_operation(returned_name):
    calls=[]
    def handler(request):
        body=json.loads(request.content);calls.append(body)
        if body['method']=='initialize':return rpc_response(request,{'protocolVersion':'2025-03-26'})
        if body['method']=='tools/list':return rpc_response(request,{'tools':[tool('nasiko_search_tools')]})
        assert request.headers['traceparent']==TRACE
        if body['params']['name']=='nasiko_search_tools':
            assert body['params']['arguments']=={'query':'firecrawl_search','limit':5}
            return rpc_response(request,{'structuredContent':{'tools':[tool(returned_name)]},'isError':False})
        assert returned_name=='connector__firecrawl_search' and body['params']['name']==returned_name
        return rpc_response(request,{'structuredContent':{'data':{'web':[{'url':'https://example.com/job'}]}},'isError':False})
    async def scenario():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
            return await RetrievalClient(gateway_config(),client=http).search('public job',1,traceparent=TRACE)
    if returned_name.endswith('send_email'):
        with pytest.raises(RetrievalError,match='tool_not_granted'):run(scenario())
        assert len(calls)==3
    else:
        assert run(scenario())['documents'][0]['url']=='https://example.com/job'
        assert len(calls)==4


def test_gateway_adds_only_advertised_required_public_objective():
    selected=tool();selected['inputSchema']['properties']['objective']={'type':'string'};selected['inputSchema']['required'].append('objective')
    calls=[]
    async def scenario():
        async with httpx.AsyncClient(transport=httpx.MockTransport(gateway_handler(calls,catalog=[selected]))) as http:
            return await RetrievalClient(gateway_config(),client=http).search('public job',1,traceparent=TRACE)
    run(scenario())
    args=calls[-1]['params']['arguments']
    assert args['objective']=='Find and read public job opportunities and official hiring policies.'
    assert args['query']=='public job' and args['limit']==1


@pytest.mark.parametrize("status", [401, 403, 429, 500, 307])
def test_gateway_failure_never_tries_direct_key_or_redirect(status):
    hosts = []
    def respond(request):
        hosts.append(request.url.host)
        return httpx.Response(status, headers={"Location": "https://api.firecrawl.dev/v2/search"}, text="gateway-secret private content")
    async def scenario():
        async with httpx.AsyncClient(transport=httpx.MockTransport(respond), follow_redirects=True) as http:
            with pytest.raises(RetrievalError) as error:
                await RetrievalClient(gateway_config(), client=http).search("secret-query", traceparent=TRACE)
            assert error.value.http_status == status
            assert "secret" not in str(error.value)
    run(scenario())
    assert hosts == ["gateway.example.test"]


def test_partial_gateway_config_does_not_select_available_direct_key():
    with pytest.raises(RetrievalError, match="incomplete_gateway_configuration"):
        RetrievalClient(RetrievalConfig(gateway_token="partial", firecrawl_api_key="direct"))
    assert RetrievalClient(RetrievalConfig(mode="direct", gateway_token="ignored", firecrawl_api_key="direct")).provider == "firecrawl-direct"


def test_gateway_requires_real_inbound_trace_before_network():
    async def scenario():
        def no_network(request):
            pytest.fail("Missing or invalid traceparent must not make requests")
        async with httpx.AsyncClient(transport=httpx.MockTransport(no_network)) as http:
            retrieval = RetrievalClient(gateway_config(), client=http)
            for value in (None, "invented", "00-" + "0" * 32 + "-" + "1" * 16 + "-01"):
                with pytest.raises(RetrievalError, match="authorized_traceparent_required"):
                    await retrieval.search("public", traceparent=value)
    run(scenario())


@pytest.mark.parametrize("catalog,code", [
    ([tool("firecrawl_crawl")], "tool_not_granted"),
    ([tool("a__firecrawl_search"), tool("b__firecrawl_search")], "ambiguous_tool"),
    ([{"name": "firecrawl_search", "inputSchema": {"type": "object", "required": ["execute_script"]}}], "unsupported_tool_schema"),
])
def test_allowlist_ambiguity_and_schema_rejected_before_call(catalog, code):
    calls = []
    async def scenario():
        async with httpx.AsyncClient(transport=httpx.MockTransport(gateway_handler(calls, catalog=catalog))) as http:
            with pytest.raises(RetrievalError, match=code):
                await RetrievalClient(gateway_config(), client=http).search("public", traceparent=TRACE)
    run(scenario())
    assert [c["method"] for c in calls] == ["initialize", "tools/list"]


def test_exact_tool_override_and_fresh_catalog_each_operation():
    calls = []
    catalog = [tool("a__firecrawl_search"), tool("b__firecrawl_search")]
    async def scenario():
        async with httpx.AsyncClient(transport=httpx.MockTransport(gateway_handler(calls, catalog=catalog))) as http:
            retrieval = RetrievalClient(gateway_config(gateway_search_tool="b__firecrawl_search"), client=http)
            await retrieval.search("one", traceparent=TRACE)
            await retrieval.search("two", traceparent=TRACE)
    run(scenario())
    assert len([c for c in calls if c["method"] == "tools/list"]) == 2
    assert all(c["params"]["name"] == "b__firecrawl_search" for c in calls if c["method"] == "tools/call")


@pytest.mark.parametrize("code,expected", [(-32000, "tool_blocked"), (-32001, "approval_required"), (-32002, "connector_authorization_required")])
def test_gateway_permission_errors_return_safe_typed_outcome_without_fallback(code, expected):
    calls = []
    error = {"code": code, "message": "secret echoed", "data": {"hitl_request_ids": ["approval-123", "invalid secret value"]}}
    async def scenario():
        async with httpx.AsyncClient(transport=httpx.MockTransport(gateway_handler(calls, call_error=error))) as http:
            with pytest.raises(RetrievalError, match=expected) as caught:
                await RetrievalClient(gateway_config(), client=http).search("public", traceparent=TRACE)
            assert caught.value.request_ids == ("approval-123",)
            assert "secret" not in str(caught.value)
    run(scenario())
    assert len(calls) == 3


def test_gateway_health_is_metadata_only_and_does_not_execute_tools():
    calls = []
    catalog = [tool(), tool("private-user-connector__firecrawl_scrape", "scrape"), tool("send_email")]
    async def scenario():
        async with httpx.AsyncClient(transport=httpx.MockTransport(gateway_handler(calls, catalog=catalog))) as http:
            result = await RetrievalClient(gateway_config(), client=http).health_check()
            assert result["status"] == "catalog_verified"
            assert result["available_operations"] == ["search", "scrape"]
            assert result["tool_execution_verified"] is False
            assert result["catalog_tool_count"] == 3
            encoded = json.dumps(result)
            assert "private-user" not in encoded and "gateway-secret" not in encoded and GATEWAY not in encoded
    run(scenario())
    assert [c["method"] for c in calls] == ["initialize", "tools/list"]


def test_direct_credential_health_does_not_return_account_data():
    def respond(request):
        assert request.method == "GET"
        assert str(request.url) == "https://api.firecrawl.dev/v2/team/credit-usage"
        return httpx.Response(200, json={"success": True, "data": {"remainingCredits": 77, "planCredits": 12345, "private": "account-secret"}})
    async def scenario():
        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
            result = await RetrievalClient(RetrievalConfig(firecrawl_api_key="direct-secret"), client=http).health_check()
            assert result["credits_available"] is True
            assert result["verified"] is True and result["tool_execution_verified"] is False
            assert "12345" not in json.dumps(result) and "secret" not in json.dumps(result)
    run(scenario())


def test_direct_search_and_scrape_use_isolated_key_and_preserve_markdown(tmp_path):
    calls = []
    def respond(request):
        calls.append(request.url.path)
        assert request.headers["Authorization"] == "Bearer direct-secret"
        assert "traceparent" not in request.headers
        assert request.method == "POST"
        payload = json.loads(request.content)
        if request.url.path.endswith("search"):
            assert payload == {"query": "private-query", "limit": 1}
            return httpx.Response(200, json={"success": True, "data": {"web": [{"url": "https://example.com", "title": "Example"}]}})
        assert payload == {"url": "https://example.com", "formats": ["markdown"]}
        return httpx.Response(200, json={"success": True, "data": {"markdown": "# Full public page\nDetails", "metadata": {"sourceURL": "https://example.com", "title": "Example"}}})
    log = tmp_path / "retrieval.jsonl"
    async def scenario():
        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
            retrieval = RetrievalClient(RetrievalConfig(mode="direct", gateway_url=GATEWAY, gateway_token="gateway-secret", firecrawl_api_key="direct-secret"), client=http, telemetry=LocalTelemetry(log))
            await retrieval.search("private-query", 1)
            result = await retrieval.scrape("https://example.com")
            assert result["documents"][0]["markdown"] == "# Full public page\nDetails"
            assert not http.is_closed
    run(scenario())
    assert calls == ["/v2/search", "/v2/scrape"]
    logged = log.read_text()
    assert "secret" not in logged and "private-query" not in logged and "Full public page" not in logged
    assert "duration_ms" in logged


def test_gateway_scrape_accepts_structured_content():
    calls = []
    result = {"structuredContent": {"data": {"markdown": "A public page"}}, "isError": False}
    async def scenario():
        async with httpx.AsyncClient(transport=httpx.MockTransport(gateway_handler(calls, catalog=[tool("firecrawl_scrape", "scrape")], result=result))) as http:
            response = await RetrievalClient(gateway_config(), client=http).scrape("https://example.com", traceparent=TRACE)
            assert response["documents"] == [{"url": "https://example.com", "title": None, "description": None, "markdown": "A public page"}]
    run(scenario())


@pytest.mark.parametrize("url", ["http://localhost/private", "http://127.0.0.1/", "http://169.254.169.254/", "https://user:secret@example.com", "file:///etc/passwd"])
def test_scrape_rejects_private_or_credential_urls_before_network(url):
    async def scenario():
        with pytest.raises(RetrievalError, match="invalid_public_url"):
            await RetrievalClient(RetrievalConfig(firecrawl_api_key="key")).scrape(url)
    run(scenario())


def test_disabled_and_configuration_representation_are_safe():
    config = gateway_config()
    assert "secret" not in repr(config) and GATEWAY not in repr(config)
    disabled = RetrievalClient(RetrievalConfig.from_env({}))
    assert disabled.status()["configured"] is False
    assert run(disabled.health_check())["error_code"] == "not_configured"
    assert RetrievalClient(RetrievalConfig.from_env({"CAREERFLOW_RETRIEVAL_MODE": "disabled", "FIRECRAWL_API_KEY": "key"})).provider == "unavailable"


def test_gateway_invalid_rpc_id_and_tool_error_fail_closed():
    async def mismatch():
        async with httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(200, json={"jsonrpc": "2.0", "id": "wrong", "result": {}}))) as http:
            result = await RetrievalClient(gateway_config(), client=http).health_check()
            assert result["verified"] is False and result["error_code"] == "invalid_rpc_response"
    run(mismatch())
    async def tool_error():
        async with httpx.AsyncClient(transport=httpx.MockTransport(gateway_handler([], result={"isError": True, "content": [{"type": "text", "text": "secret failure"}]}))) as http:
            with pytest.raises(RetrievalError, match="tool_error"):
                await RetrievalClient(gateway_config(), client=http).search("public", traceparent=TRACE)
    run(tool_error())
