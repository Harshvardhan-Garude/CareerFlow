"""Local measured telemetry and optional Nasiko-compatible read-only adapters.

Adapters are deliberately unavailable without explicit settings. Their presence is
not evidence of a hosted Nasiko deployment or a verified dashboard trace.
"""
from __future__ import annotations

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import threading
import time

import httpx


class LocalTelemetry:
    ALLOWED = {"workflow_id", "application_id", "activity", "attempt", "duration_ms", "provider", "mode",
               "model", "prompt_tokens", "completion_tokens", "total_tokens", "error_type", "tool", "status"}

    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()

    def event(self, name: str, **details) -> dict:
        record = {"event": name, "time": datetime.now(timezone.utc).isoformat(), "pid": os.getpid(),
                  **{k: v for k, v in details.items() if k in self.ALLOWED}}
        with self._lock, self.path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")
        return record


class NasikoRouter:
    def __init__(self, base_url: str | None = None, api_key: str | None = None, model: str | None = None,
                 telemetry: LocalTelemetry | None = None, client: httpx.Client | None = None):
        self.base_url = base_url or os.getenv("OPENAI_BASE_URL", "")
        self.api_key = api_key or os.getenv("OPENAI_API_KEY", "")
        self.model = model or os.getenv("OPENAI_MODEL", "")
        self.telemetry, self.client = telemetry, client

    @property
    def configured(self):
        return bool(self.base_url and self.api_key and self.model)

    def complete(self, messages: list[dict], workflow_id: str | None = None) -> dict:
        if not self.configured:
            raise ValueError("Nasiko model routing unavailable: set OPENAI_BASE_URL, OPENAI_API_KEY and OPENAI_MODEL")
        if not self.base_url.startswith("https://"):
            raise ValueError("Model routing requires an HTTPS endpoint")
        client = self.client or httpx.Client(timeout=45, follow_redirects=False)
        start = time.perf_counter()
        try:
            response = client.post(self.base_url.rstrip("/") + "/chat/completions",
                                   headers={"Authorization": f"Bearer {self.api_key}"},
                                   json={"model": self.model, "messages": messages, "temperature": 0})
            response.raise_for_status()
            result = response.json()
            content = result["choices"][0]["message"]["content"]
            usage = result.get("usage") or {}
            metrics = {key: usage.get(key) for key in ("prompt_tokens", "completion_tokens", "total_tokens")}
            if self.telemetry:
                self.telemetry.event("model_completed", workflow_id=workflow_id, provider="nasiko-compatible-router",
                                     mode="LIVE", model=self.model, duration_ms=round((time.perf_counter() - start) * 1000, 2), **metrics)
            return {"content": content, "usage": metrics, "mode": "LIVE", "model": self.model}
        except Exception as exc:
            if self.telemetry:
                self.telemetry.event("model_failed", workflow_id=workflow_id, model=self.model,
                                     error_type=type(exc).__name__, duration_ms=round((time.perf_counter() - start) * 1000, 2))
            raise
        finally:
            if self.client is None:
                client.close()


class NasikoReadOnlyGateway:
    ALLOWED_TOOLS = {"firecrawl_search", "firecrawl_scrape"}

    def __init__(self, url: str | None = None, token: str | None = None, telemetry: LocalTelemetry | None = None):
        self.url = url or os.getenv("MCP_GATEWAY_URL", "")
        self.token = token or os.getenv("MCP_GATEWAY_TOKEN", "")
        self.telemetry = telemetry

    @property
    def configured(self):
        return bool(self.url and self.token)

    async def call(self, name: str, arguments: dict, workflow_id: str | None = None):
        if not self.configured:
            raise ValueError("Nasiko MCP gateway unavailable: configure MCP_GATEWAY_URL and MCP_GATEWAY_TOKEN")
        if not self.url.startswith("https://"):
            raise ValueError("MCP gateway requires HTTPS")
        if name not in self.ALLOWED_TOOLS:
            raise ValueError("Only read-only Firecrawl search/scrape tools are allowed")
        # SDK handles MCP framing, negotiation and session lifetime; no invented gateway protocol.
        from mcp import ClientSession
        from mcp.client.streamable_http import streamable_http_client
        start = time.perf_counter()
        try:
            async with httpx.AsyncClient(headers={"Authorization": f"Bearer {self.token}"}, timeout=45) as client:
                async with streamable_http_client(self.url, http_client=client) as (read, write, _):
                    async with ClientSession(read, write) as session:
                        await session.initialize()
                        advertised = await session.list_tools()
                        if name not in {tool.name for tool in advertised.tools}:
                            raise ValueError("The requested read-only tool is not granted by the gateway")
                        result = await session.call_tool(name, arguments)
                        if result.isError:
                            raise RuntimeError("Gateway returned a tool error")
            if self.telemetry:
                self.telemetry.event("tool_completed", workflow_id=workflow_id, tool=name, provider="nasiko-mcp",
                                     mode="LIVE", duration_ms=round((time.perf_counter() - start) * 1000, 2))
            return result.model_dump()
        except Exception as exc:
            if self.telemetry:
                self.telemetry.event("tool_failed", workflow_id=workflow_id, tool=name, error_type=type(exc).__name__,
                                     duration_ms=round((time.perf_counter() - start) * 1000, 2))
            raise
