"""Original minimal model-free A2A service; no local CareerFlow data access."""
from contextlib import nullcontext
import json
import os
from pathlib import Path
import re
from uuid import uuid4
from urllib.parse import urlsplit

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, StreamingResponse

from careerflow.retrieval import RetrievalClient, RetrievalConfig, RetrievalError


app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
CARD = json.loads((Path(__file__).resolve().parents[1] / "AgentCard.json").read_text())


def _tracer():
    from opentelemetry import trace
    endpoint = os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT")
    if endpoint:
        from opentelemetry.sdk.resources import Resource
        from opentelemetry.sdk.trace import TracerProvider
        from opentelemetry.sdk.trace.export import BatchSpanProcessor
        from opentelemetry.exporter.otlp.proto.grpc.trace_exporter import OTLPSpanExporter
        provider = TracerProvider(resource=Resource.create({"service.name": os.getenv("OTEL_SERVICE_NAME", "careerflow-research")}))
        provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter(endpoint=endpoint)))
        trace.set_tracer_provider(provider)
    return trace.get_tracer("careerflow.public_research")


TRACER = _tracer()


@app.get("/")
@app.get("/health")
@app.get("/jsonrpc")
async def health():
    return {"status": "ok", "agent": "careerflow-research", "model_free": True,
            "version": CARD["version"],
            "private_data_access": False, "otel_export_configured": bool(os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT"))}


@app.get("/.well-known/agent-card.json")
@app.get("/.well-known/agent.json")
async def card():
    return CARD


def client_factory():
    # A hosted request always uses the injected gateway. It cannot pick up the
    # local direct key or silently fall back when flow authorization expires.
    return RetrievalClient(RetrievalConfig(mode="gateway", gateway_url=os.getenv("MCP_GATEWAY_URL", ""),
                                          gateway_token=os.getenv("MCP_GATEWAY_TOKEN", ""), timeout_seconds=45,
                                          allow_injected_internal_http=True))


def parse_input(message):
    parts = message.get("parts") or []
    texts = [part["text"] for part in parts if isinstance(part, dict) and isinstance(part.get("text"), str)]
    if sum(map(len, texts)) > 16000:
        raise ValueError("INPUT_LIMIT")
    # The hosted conversation proxy may prepend context. Only a deliberately
    # marked, bounded structured public request is extracted from that wrapper.
    marker = "CAREERFLOW_PUBLIC_REQUEST="
    # Nasiko adds a separate context part. Do not concatenate it into the user's
    # JSON or treat JSON quoted in that context as a new request.
    candidates = [text[len(marker):].strip() for text in texts if text.startswith(marker)]
    if not candidates:
        candidates = [text.strip() for text in texts if text.lstrip().startswith("{")]
    if len(candidates) != 1:
        raise ValueError("SINGLE_PUBLIC_REQUEST_REQUIRED")
    value = json.loads(candidates[0])
    if not isinstance(value, dict) or set(value) - {"operation", "query", "url", "limit", "workflow_id", "activity_id"}:
        raise ValueError("PUBLIC_RESEARCH_INPUT_REQUIRED")
    if value.get("operation") not in {"search", "scrape", "capabilities"}:
        raise ValueError("READ_ONLY_OPERATION_REQUIRED")
    for key in ("workflow_id", "activity_id"):
        if value.get(key) and not re.fullmatch(r"[A-Za-z0-9_.:-]{1,160}", value[key]):
            raise ValueError("INVALID_CORRELATION")
    return value


async def research(value, traceparent):
    client = client_factory()
    operation = value["operation"]
    if operation == "capabilities":
        return await client.health_check(traceparent=traceparent)
    if operation == "search":
        query, limit = value.get("query"), value.get("limit", 1)
        if not isinstance(query, str) or len(query) > 500 or type(limit) is not int or not 1 <= limit <= 3:
            raise ValueError("SEARCH_LIMIT")
        return await client.search(query, limit=limit, traceparent=traceparent)
    if not isinstance(value.get("url"), str):
        raise ValueError("PUBLIC_URL_REQUIRED")
    return await client.scrape(value["url"], traceparent=traceparent)


@app.post("/")
@app.post("/jsonrpc")
async def rpc(request: Request):
    try:
        if int(request.headers.get("content-length", "0")) > 16000:
            return JSONResponse({"error": "INPUT_LIMIT"}, status_code=413)
        envelope = await request.json()
        identifier = envelope.get("id")
        method = envelope.get("method")
        if method not in {"message/send", "message/stream", "SendMessage", "SendStreamingMessage"}:
            return {"jsonrpc": "2.0", "id": identifier, "error": {"code": -32601, "message": "Only A2A message operations are supported"}}
        message = envelope.get("params", {}).get("message", {})
        value = parse_input(message)
    except (ValueError, TypeError, AttributeError) as exc:
        parts = message.get("parts", []) if isinstance(locals().get("message"), dict) else []
        diagnostic = {"reason": "JSON_TEXT_REQUIRED" if isinstance(exc, json.JSONDecodeError) else "INVALID_INPUT",
                      "part_count": len(parts), "text_lengths": [len(p.get("text", "")) for p in parts if isinstance(p, dict) and isinstance(p.get("text"), str)],
                      "json_error_position": exc.pos if isinstance(exc, json.JSONDecodeError) else None}
        return {"jsonrpc": "2.0", "id": None, "error": {"code": -32602, "message": "Invalid bounded public research input " + json.dumps(diagnostic)}}
    # Extract per request. Never retain a previous flow header for a later retry.
    inbound = request.headers.get("traceparent")
    from opentelemetry.propagate import extract
    context = extract({"traceparent": inbound}) if inbound else None
    state, data = "completed", None
    with TRACER.start_as_current_span("careerflow.research." + value["operation"], context=context) as span:
        span.set_attribute("careerflow.operation", value["operation"])
        for key in ("workflow_id", "activity_id"):
            if value.get(key):
                span.set_attribute("careerflow." + key, value[key])
        try:
            data = await research(value, inbound)
            span.set_attribute("careerflow.success", True)
        except RetrievalError as exc:
            state = "auth-required" if exc.code in {"approval_required", "connector_authorization_required", "authorized_traceparent_required"} else "failed"
            data = {"error_code": exc.code, "approval_request_ids": list(exc.request_ids), "provider": "nasiko-mcp"}
            if exc.code == "invalid_gateway_endpoint":
                endpoint = urlsplit(os.getenv("MCP_GATEWAY_URL", ""))
                data["endpoint_metadata"] = {"scheme": endpoint.scheme, "hostname": endpoint.hostname}
            span.set_attribute("careerflow.error_code", exc.code)
        except (ValueError, TypeError):
            state, data = "failed", {"error_code": "INVALID_PUBLIC_RESEARCH_REQUEST"}
            span.set_attribute("careerflow.error_code", "INVALID_PUBLIC_RESEARCH_REQUEST")
        except Exception:
            state, data = "failed", {"error_code": "RESEARCH_UNAVAILABLE"}
            span.set_attribute("careerflow.error_code", "RESEARCH_UNAVAILABLE")
    result = {"id": uuid4().hex, "contextId": message.get("contextId") or uuid4().hex,
              "status": {"state": state}, "artifacts": [{"artifactId": uuid4().hex,
              "parts": [{"text": json.dumps({"research": data, "model_calls": 0,
                         "nasiko": {"agent": "careerflow-research", "version": CARD["version"], "session_id": message.get("contextId"),
                                    "trace_id": inbound.split("-")[1] if inbound and re.fullmatch(r"00-[0-9a-f]{32}-[0-9a-f]{16}-[0-9a-f]{2}", inbound) else None,
                                    "state": state},
                         "correlation": {key: value[key] for key in ("workflow_id", "activity_id") if value.get(key)}})}]}]}
    response = {"jsonrpc": "2.0", "id": identifier, "result": {"task": result}}
    if method in {"message/stream", "SendStreamingMessage"}:
        async def events():
            def event(value):
                return "data: " + json.dumps({"jsonrpc": "2.0", "id": identifier, "result": value}) + "\n\n"
            yield event({"task": {"id": result["id"], "contextId": result["contextId"], "status": {"state": "TASK_STATE_WORKING"}}})
            yield event({"artifactUpdate": {"taskId": result["id"], "contextId": result["contextId"],
                         "artifact": result["artifacts"][0], "append": False, "lastChunk": True}})
            yield event({"statusUpdate": {"taskId": result["id"], "contextId": result["contextId"],
                         "status": {"state": "TASK_STATE_" + state.replace("-", "_").upper()}, "final": True}})
        return StreamingResponse(events(), media_type="text/event-stream")
    return response
