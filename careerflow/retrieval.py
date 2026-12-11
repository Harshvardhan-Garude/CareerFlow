"""Read-only retrieval through Nasiko MCP or the separate Firecrawl API.

No dotenv loading, credential discovery, automatic retries or cross-provider fallback.
The caller supplies the current authorized Nasiko traceparent; we never invent one.
Protocol references (original implementation, no starter code copied):
https://docs.nasiko.com/build/mcp/agent-integration
https://docs.firecrawl.dev/api-reference/endpoint/search
https://docs.firecrawl.dev/api-reference/endpoint/scrape
"""
from __future__ import annotations

from collections.abc import Mapping
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass, field
from datetime import datetime, timezone
import ipaddress
import json
import math
import os
import re
import time
from urllib.parse import urlsplit, urlunsplit, parse_qsl, urlencode
from uuid import uuid4

import httpx


class RetrievalError(RuntimeError):
    """A safe error: never includes provider messages, URLs, queries or credentials."""

    def __init__(self, code: str, *, http_status: int | None = None,
                 request_ids: tuple[str, ...] = ()):
        self.code = code
        self.http_status = http_status
        self.request_ids = request_ids
        super().__init__(f"Retrieval unavailable ({code})")


@dataclass(frozen=True)
class RetrievalConfig:
    mode: str = "auto"
    gateway_url: str = field(default="", repr=False)
    gateway_token: str = field(default="", repr=False)
    firecrawl_api_key: str = field(default="", repr=False)
    timeout_seconds: float = 60.0
    # An exact, advertised namespaced tool can resolve duplicate connectors.
    gateway_search_tool: str = ""
    gateway_scrape_tool: str = ""
    # Nasiko injects a private service endpoint inside its own cluster. This
    # opt-in is never loaded from local environment configuration.
    allow_injected_internal_http: bool = False

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> "RetrievalConfig":
        values = os.environ if env is None else env
        try:
            timeout = float(values.get("CAREERFLOW_RETRIEVAL_TIMEOUT_SECONDS", "60"))
        except (TypeError, ValueError):
            raise RetrievalError("invalid_configuration") from None
        return cls(
            mode=values.get("CAREERFLOW_RETRIEVAL_MODE", "auto").strip().lower(),
            gateway_url=values.get("MCP_GATEWAY_URL", "").strip(),
            gateway_token=values.get("MCP_GATEWAY_TOKEN", "").strip(),
            firecrawl_api_key=values.get("FIRECRAWL_API_KEY", "").strip(),
            timeout_seconds=timeout,
            gateway_search_tool=values.get("CAREERFLOW_MCP_SEARCH_TOOL", "").strip(),
            gateway_scrape_tool=values.get("CAREERFLOW_MCP_SCRAPE_TOOL", "").strip(),
        )


PUBLIC_JOB_QUERY_KEYS = frozenset({"gh_jid", "jobid", "job_id", "job", "jid", "id", "requisitionid", "requisition_id", "reqid", "req_id", "positionid", "position_id", "vacancyid", "vacancy_id", "currentjobid", "lang", "hl", "locale"})


def _public_url(value: str) -> str:
    try:
        parsed = urlsplit(value)
        host = (parsed.hostname or "").lower().rstrip(".")
        if (parsed.scheme not in {"https", "http"} or not host or parsed.username
                or parsed.password or parsed.fragment or any(c.isspace() for c in value)
                or host == "localhost" or host.endswith((".localhost", ".local", ".internal"))
                or "." not in host):
            raise ValueError
        try:
            address = ipaddress.ip_address(host)
        except ValueError:
            address = None
        if address is not None and not address.is_global:
            raise ValueError
        _ = parsed.port
    except (TypeError, ValueError):
        raise RetrievalError("invalid_public_url") from None
    query = [(key, item) for key, item in parse_qsl(parsed.query, keep_blank_values=False)
             if key.casefold() in PUBLIC_JOB_QUERY_KEYS and re.fullmatch(r"[A-Za-z0-9_.-]{1,160}", item)]
    return urlunsplit((parsed.scheme, parsed.netloc, parsed.path, urlencode(query), ""))


def _valid_traceparent(value: str | None) -> bool:
    if not isinstance(value, str) or not re.fullmatch(r"00-[0-9a-f]{32}-[0-9a-f]{16}-[0-9a-f]{2}", value):
        return False
    return value[3:35] != "0" * 32 and value[36:52] != "0" * 16


@contextmanager
def _preserve_gateway_trace():
    """Prevent optional HTTP instrumentation replacing the authorized flow header."""
    try:
        from opentelemetry import context
        from opentelemetry.instrumentation.utils import _SUPPRESS_INSTRUMENTATION_KEY
    except ImportError:
        yield
        return
    previous = context.attach(context.set_value(_SUPPRESS_INSTRUMENTATION_KEY, True))
    try:
        yield
    finally:
        context.detach(previous)


class RetrievalClient:
    """Async facade. An injected AsyncClient remains owned by its caller.

    search/scrape return {provider, mode, operation, retrieved_at, duration_ms,
    documents, untrusted_content}. health_check returns metadata only and does
    not execute a search/scrape. status() never performs network I/O.
    """

    DIRECT_URL = "https://api.firecrawl.dev/v2"
    _TOOLS = {"search": "firecrawl_search", "scrape": "firecrawl_scrape"}

    def __init__(self, config: RetrievalConfig | None = None, *,
                 client: httpx.AsyncClient | None = None, telemetry=None):
        self._config = config if config is not None else RetrievalConfig.from_env()
        self._http = client
        self._telemetry = telemetry
        self._route = self._select_route()

    def _select_route(self) -> str:
        config = self._config
        if config.mode not in {"auto", "gateway", "direct", "disabled"}:
            raise RetrievalError("invalid_configuration")
        if not math.isfinite(config.timeout_seconds) or not 0 < config.timeout_seconds <= 180:
            raise RetrievalError("invalid_configuration")
        if config.mode == "disabled":
            return "disabled"
        gateway_present = bool(config.gateway_url or config.gateway_token)
        use_gateway = config.mode == "gateway" or (config.mode == "auto" and gateway_present)
        if use_gateway:
            if not (config.gateway_url and config.gateway_token):
                raise RetrievalError("incomplete_gateway_configuration")
            try:
                url = urlsplit(config.gateway_url)
                internal_http = (config.allow_injected_internal_http and url.scheme == "http" and bool(url.hostname)
                                 and (url.hostname in {"server", "mcp-gateway", "nasiko-mcp-gateway", "10.24.0.15"}
                                      or url.hostname.endswith(".svc.cluster.local")))
                if ((url.scheme != "https" and not internal_http) or not url.hostname or url.username or url.password
                        or url.query or url.fragment or any(c.isspace() for c in config.gateway_url)):
                    raise ValueError
                _ = url.port
            except ValueError:
                raise RetrievalError("invalid_gateway_endpoint") from None
            for operation, setting in (("search", config.gateway_search_tool), ("scrape", config.gateway_scrape_tool)):
                if setting and not self._allowed_name(setting, operation):
                    raise RetrievalError("tool_not_allowlisted")
            return "gateway"
        if config.firecrawl_api_key:
            return "direct"
        if config.mode == "direct":
            raise RetrievalError("missing_direct_configuration")
        return "disabled"

    @property
    def provider(self) -> str:
        return {"gateway": "nasiko-mcp", "direct": "firecrawl-direct", "disabled": "unavailable"}[self._route]

    def status(self) -> dict:
        return {"provider": self.provider, "configured": self._route != "disabled",
                "verified": False, "fallback_enabled": False,
                "requires_inbound_traceparent": self._route == "gateway"}

    async def health_check(self, *, traceparent: str | None = None) -> dict:
        """Authenticate without retrieving pages; discard account/catalog contents."""
        start = time.perf_counter()
        result = {**self.status(), "checked_at": datetime.now(timezone.utc).isoformat(),
                  "tool_execution_verified": False}
        try:
            self._require_enabled()
            if self._route == "gateway":
                catalog = await self._catalog(traceparent)
                available, ambiguous = [], []
                for operation in self._TOOLS:
                    try:
                        await self._operation_tool(catalog, operation, traceparent)
                        available.append(operation)
                    except RetrievalError as exc:
                        if exc.code == "ambiguous_tool":
                            ambiguous.append(operation)
                result.update(verified=True, status="catalog_verified", available_operations=available,
                              ambiguous_operations=ambiguous, catalog_tool_count=len(catalog),
                              metadata_search_available=any(entry.get("name") == "nasiko_search_tools" for entry in catalog))
            else:
                payload = await self._request("GET", self.DIRECT_URL + "/team/credit-usage",
                                              self._config.firecrawl_api_key)
                if payload.get("success") is not True:
                    raise RetrievalError("provider_error")
                account = payload.get("data") if isinstance(payload.get("data"), dict) else {}
                remaining = account.get("remainingCredits")
                result.update(verified=True, status="credential_verified", available_operations=["search", "scrape"],
                              credits_available=(remaining > 0) if isinstance(remaining, (int, float)) else None)
        except RetrievalError as exc:
            result.update(status="unavailable", error_code=exc.code)
            if exc.http_status is not None:
                result["http_status"] = exc.http_status
        result["duration_ms"] = round((time.perf_counter() - start) * 1000, 2)
        return result

    async def search(self, query: str, limit: int = 5, *, traceparent: str | None = None,
                     workflow_id: str | None = None) -> dict:
        if not isinstance(query, str) or not query.strip() or len(query) > 2000:
            raise RetrievalError("invalid_query")
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 10:
            raise RetrievalError("invalid_limit")
        return await self._retrieve("search", {"query": query.strip(), "limit": limit}, traceparent, workflow_id)

    async def scrape(self, url: str, *, traceparent: str | None = None,
                     workflow_id: str | None = None) -> dict:
        return await self._retrieve("scrape", {"url": _public_url(url), "formats": ["markdown"]},
                                    traceparent, workflow_id)

    async def _retrieve(self, operation: str, arguments: dict, traceparent: str | None,
                        workflow_id: str | None) -> dict:
        start = time.perf_counter()
        try:
            self._require_enabled()
            if self._route == "gateway":
                if not _valid_traceparent(traceparent):
                    raise RetrievalError("authorized_traceparent_required")
                catalog = await self._catalog(traceparent)
                selected = await self._operation_tool(catalog, operation, traceparent)
                schema = selected.get("inputSchema") or {}
                if "objective" in schema.get("required", []) and (schema.get("properties", {}).get("objective") or {}).get("type") == "string":
                    arguments = {**arguments, "objective": "Find and read public job opportunities and official hiring policies."}
                self._validate_schema(selected, arguments)
                payload = await self._rpc("tools/call", {"name": selected["name"], "arguments": arguments}, traceparent)
                if payload.get("isError"):
                    raise RetrievalError("tool_error")
                payload = self._tool_payload(payload)
            else:
                payload = await self._request("POST", self.DIRECT_URL + "/" + operation,
                                              self._config.firecrawl_api_key, body=arguments)
            if isinstance(payload, dict) and payload.get("success") is False:
                raise RetrievalError("provider_error")
            documents = self._documents(payload, operation, arguments)
            result = {"provider": self.provider, "mode": "LIVE", "operation": operation,
                      "retrieved_at": datetime.now(timezone.utc).isoformat(),
                      "duration_ms": round((time.perf_counter() - start) * 1000, 2),
                      "documents": documents, "untrusted_content": True}
            self._record("retrieval_completed", operation, workflow_id, start)
            return result
        except RetrievalError as exc:
            self._record("retrieval_failed", operation, workflow_id, start, exc.code)
            raise

    def _require_enabled(self):
        if self._route == "disabled":
            raise RetrievalError("not_configured")

    def _record(self, event: str, operation: str, workflow_id: str | None,
                start: float, error: str | None = None):
        if self._telemetry:
            self._telemetry.event(event, provider=self.provider, mode="LIVE", tool=operation,
                                  workflow_id=workflow_id, error_type=error,
                                  duration_ms=round((time.perf_counter() - start) * 1000, 2))

    async def _request(self, method: str, url: str, secret: str, *, body: dict | None = None,
                       traceparent: str | None = None) -> dict:
        headers = {"Authorization": "Bearer " + secret, "Accept": "application/json"}
        if traceparent:
            headers["traceparent"] = traceparent
        client = self._http or httpx.AsyncClient(trust_env=False)
        try:
            # No URL/query/response-body logging; redirects cannot move credentials.
            with _preserve_gateway_trace() if self._route == "gateway" else nullcontext():
                response = await client.request(method, url, headers=headers, json=body,
                                                timeout=self._config.timeout_seconds, follow_redirects=False)
            if response.status_code == 401:
                raise RetrievalError("authentication_failed", http_status=401)
            if response.status_code == 403:
                raise RetrievalError("authorization_failed", http_status=403)
            if not 200 <= response.status_code < 300:
                raise RetrievalError("http_error", http_status=response.status_code)
            if len(response.content) > 4_000_000:
                raise RetrievalError("response_too_large")
            try:
                payload = response.json()
            except ValueError:
                raise RetrievalError("invalid_response") from None
            if not isinstance(payload, dict):
                raise RetrievalError("invalid_response")
            return payload
        except httpx.TimeoutException:
            raise RetrievalError("timeout") from None
        except httpx.HTTPError:
            raise RetrievalError("network_error") from None
        finally:
            if self._http is None:
                await client.aclose()

    async def _rpc(self, method: str, params: dict, traceparent: str | None) -> dict:
        identifier = uuid4().hex
        result = await self._request("POST", self._config.gateway_url, self._config.gateway_token,
                                     body={"jsonrpc": "2.0", "id": identifier, "method": method, "params": params},
                                     traceparent=traceparent)
        if result.get("jsonrpc") != "2.0" or result.get("id") != identifier:
            raise RetrievalError("invalid_rpc_response")
        if isinstance(result.get("error"), dict):
            error = result["error"]
            raw_code = error.get("code")
            code = {-32000: "tool_blocked", -32001: "approval_required",
                    -32002: "connector_authorization_required"}.get(raw_code, "gateway_error") if isinstance(raw_code, int) else "gateway_error"
            data = error.get("data") or {}
            ids = data.get("hitl_request_ids", [data.get("hitl_request_id")]) if isinstance(data, dict) else []
            ids = tuple(value for value in ids if isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9_-]{1,128}", value)) if isinstance(ids, list) else ()
            raise RetrievalError(code, request_ids=ids)
        if not isinstance(result.get("result"), dict):
            raise RetrievalError("invalid_rpc_response")
        return result["result"]

    async def _catalog(self, traceparent: str | None) -> list[dict]:
        handshake = await self._rpc("initialize", {"protocolVersion": "2025-03-26", "capabilities": {},
                                                    "clientInfo": {"name": "careerflow-retrieval", "version": "0.1.0"}}, traceparent)
        if not isinstance(handshake.get("protocolVersion"), str):
            raise RetrievalError("invalid_gateway_handshake")
        catalog, cursors, params = [], set(), {}
        for _ in range(10):
            page = await self._rpc("tools/list", params, traceparent)
            if not isinstance(page.get("tools"), list):
                raise RetrievalError("invalid_tool_catalog")
            catalog.extend(item for item in page["tools"] if isinstance(item, dict))
            cursor = page.get("nextCursor")
            if cursor is None:
                return catalog
            if not isinstance(cursor, str) or cursor in cursors:
                raise RetrievalError("invalid_tool_catalog")
            cursors.add(cursor)
            params = {"cursor": cursor}
        raise RetrievalError("catalog_limit_exceeded")

    @classmethod
    def _allowed_name(cls, name: str, operation: str) -> bool:
        return bool(re.fullmatch(r"[A-Za-z0-9_-]{1,160}", name)) and name.split("__")[-1] == cls._TOOLS[operation]

    async def _operation_tool(self, catalog: list[dict], operation: str, traceparent: str | None) -> dict:
        try:
            return self._resolve_tool(catalog, operation)
        except RetrievalError as exc:
            if exc.code != "tool_not_granted" or not _valid_traceparent(traceparent):
                raise
        # Nasiko's search-mode catalog initially contains metadata tools only.
        # Invoke this exact advertised metadata search once, then accept only
        # the existing Firecrawl operation allowlist from its returned schema.
        discovery = [item for item in catalog if item.get("name") == "nasiko_search_tools"]
        if len(discovery) != 1:
            raise RetrievalError("tool_not_granted")
        arguments = {"query": self._TOOLS[operation], "limit": 5}
        self._validate_schema(discovery[0], arguments)
        response = await self._rpc("tools/call", {"name": discovery[0]["name"], "arguments": arguments}, traceparent)
        if response.get("isError"):
            raise RetrievalError("tool_discovery_failed")
        payload = self._tool_payload(response)
        candidates = payload.get("tools") if isinstance(payload, dict) else None
        if not isinstance(candidates, list) or len(candidates) > 50:
            raise RetrievalError("invalid_tool_catalog")
        return self._resolve_tool([item for item in candidates if isinstance(item, dict)], operation)

    def _resolve_tool(self, catalog: list[dict], operation: str) -> dict:
        preferred = getattr(self._config, "gateway_" + operation + "_tool")
        candidates = [entry for entry in catalog if isinstance(entry.get("name"), str)
                      and self._allowed_name(entry["name"], operation)
                      and (not preferred or entry["name"] == preferred)]
        if not candidates:
            raise RetrievalError("tool_not_granted")
        if len(candidates) != 1:
            raise RetrievalError("ambiguous_tool")
        return candidates[0]

    @staticmethod
    def _validate_schema(tool: dict, arguments: dict):
        schema = tool.get("inputSchema")
        if not isinstance(schema, dict) or schema.get("type") != "object":
            raise RetrievalError("unsupported_tool_schema")
        properties, required = schema.get("properties", {}), schema.get("required", [])
        if not isinstance(properties, dict) or not isinstance(required, list):
            raise RetrievalError("unsupported_tool_schema")
        if any(not isinstance(key, str) or key not in arguments for key in required):
            raise RetrievalError("unsupported_tool_schema")
        if schema.get("additionalProperties") is False and any(key not in properties for key in arguments):
            raise RetrievalError("unsupported_tool_schema")

    @staticmethod
    def _tool_payload(result: dict):
        structured = result.get("structuredContent")
        if isinstance(structured, dict):
            return structured
        blocks = result.get("content")
        if not isinstance(blocks, list):
            raise RetrievalError("invalid_tool_result")
        texts = [item["text"] for item in blocks if isinstance(item, dict)
                 and item.get("type") == "text" and isinstance(item.get("text"), str)]
        if len(texts) == 1:
            try:
                return json.loads(texts[0])
            except ValueError:
                pass
        if texts:
            return {"markdown": "\n".join(texts)}
        raise RetrievalError("invalid_tool_result")

    @staticmethod
    def _documents(payload, operation: str, arguments: dict) -> list[dict]:
        data = payload.get("data", payload) if isinstance(payload, dict) else payload
        if operation == "search":
            rows = data.get("web", data.get("results")) if isinstance(data, dict) else data
            if not isinstance(rows, list):
                raise RetrievalError("unsupported_search_result")
            rows = rows[:arguments["limit"]]
        else:
            rows = [data]
        documents = []
        for row in rows:
            if not isinstance(row, dict):
                raise RetrievalError("invalid_document")
            metadata = row.get("metadata") if isinstance(row.get("metadata"), dict) else {}
            source = row.get("url") or metadata.get("sourceURL") or (arguments.get("url") if operation == "scrape" else None)
            if not isinstance(source, str):
                raise RetrievalError("missing_source_url")
            source = _public_url(source)
            documents.append({"url": source, "title": row.get("title") or metadata.get("title"),
                              "description": row.get("description") or metadata.get("description"),
                              "markdown": row.get("markdown") if isinstance(row.get("markdown"), str) else None})
        return documents
