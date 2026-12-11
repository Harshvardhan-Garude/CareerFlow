"""Local authenticated CLI boundary to the isolated public Nasiko researcher.

No credential files are read here. The CLI owns its authentication. Direct
Firecrawl and OpenAI are deliberately not fallbacks for this provider.
"""
from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
import re
import shutil
import subprocess

from .retrieval import RetrievalError, _public_url


class NasikoResearchClient:
    def __init__(self, cli_path=None, agent="careerflow-research", *, runner=None):
        if agent != "careerflow-research":
            raise RetrievalError("unsupported_hosted_agent")
        self.agent = agent
        self.cli_path = str(cli_path) if cli_path else shutil.which("nasiko")
        if not self.cli_path and os.name == "nt":
            candidate = Path(os.environ.get("LOCALAPPDATA", "")) / "Programs/nasiko/nasiko.exe"
            if candidate.is_file():
                self.cli_path = str(candidate)
        self._runner = runner or subprocess.run

    def status(self):
        return {"provider": "nasiko-hosted", "agent": self.agent,
                "configured": bool(self.cli_path), "model_free": True,
                "verification": "NOT_TESTED", "direct_fallback": False}

    @staticmethod
    def _correlation(workflow_id, activity_id):
        values = {}
        for key, value in (("workflow_id", workflow_id), ("activity_id", activity_id)):
            if value is not None:
                if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_.:-]{1,160}", value):
                    raise RetrievalError("invalid_public_correlation")
                values[key] = value
        return values

    def _invoke(self, request):
        if not self.cli_path:
            raise RetrievalError("nasiko_cli_unavailable")
        arguments = [self.cli_path, "chat", "--agent", self.agent, "--new",
                     "CAREERFLOW_PUBLIC_REQUEST=" + json.dumps(request, separators=(",", ":"))]
        kwargs = {"capture_output": True, "text": True, "timeout": 110,
                  "encoding": "utf-8", "errors": "replace"}
        # The worker can hold unrelated provider credentials. The CLI needs OS
        # paths and its own stored login, not the worker's OpenAI/Firecrawl/Gmail
        # or Dapr configuration.
        allowed = {"PATH", "SYSTEMROOT", "WINDIR", "COMSPEC", "USERPROFILE", "HOME",
                   "LOCALAPPDATA", "APPDATA", "TEMP", "TMP", "HOMEDRIVE", "HOMEPATH",
                   "SSL_CERT_FILE", "SSL_CERT_DIR", "REQUESTS_CA_BUNDLE", "CURL_CA_BUNDLE",
                   "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY"}
        kwargs["env"] = {key: value for key, value in os.environ.items() if key.upper() in allowed}
        if os.name == "nt":
            kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
        try:
            completed = self._runner(arguments, **kwargs)
        except subprocess.TimeoutExpired:
            raise RetrievalError("nasiko_outcome_unknown") from None
        except OSError:
            raise RetrievalError("nasiko_cli_unavailable") from None
        # Never expose the CLI's raw diagnostic stream: it can contain account
        # identifiers or deployment URLs. A nonzero result is not retried.
        if completed.returncode:
            raise RetrievalError("nasiko_request_failed")
        # Some platform/CLI versions save the artifact but omit it from the SSE
        # display. Read only the exact freshly-created session; never resend the
        # request or inspect another session to reconstruct a missing result.
        if '"research"' not in completed.stdout:
            session = re.search(r"\bsession: (ses_[A-Za-z0-9_-]{1,100})\b", completed.stderr)
            if session:
                try:
                    history = self._runner([self.cli_path, "history", session.group(1)], **kwargs)
                except (OSError, subprocess.TimeoutExpired):
                    raise RetrievalError("nasiko_outcome_unknown") from None
                if history.returncode == 0:
                    completed.stdout = history.stdout
        output = re.sub(r"\x1b\[[0-9;]*[A-Za-z]", "", completed.stdout)
        decoder = json.JSONDecoder()
        result = None
        for match in re.finditer(r"\{", output):
            try:
                value, _ = decoder.raw_decode(output[match.start():])
            except ValueError:
                continue
            if isinstance(value, dict) and "research" in value and value.get("model_calls") == 0:
                result = value
                break
        if result is None or not isinstance(result.get("research"), dict):
            raise RetrievalError("invalid_nasiko_response")
        data = result["research"]
        if data.get("error_code"):
            allowed = {"approval_required", "connector_authorization_required", "authorized_traceparent_required",
                       "gateway_authentication_failed", "incomplete_gateway_configuration", "invalid_gateway_endpoint"}
            raise RetrievalError(data["error_code"] if data["error_code"] in allowed else "nasiko_research_failed")
        metadata = result.get("nasiko") or {}
        safe = {"agent": self.agent, "state": metadata.get("state"), "model_calls": 0}
        for key, pattern in (("session_id", r"[A-Za-z0-9_-]{1,100}"), ("trace_id", r"[0-9a-f]{32}")):
            if isinstance(metadata.get(key), str) and re.fullmatch(pattern, metadata[key]):
                safe[key] = metadata[key]
        return {**data, "provider": "nasiko-hosted", "nasiko": safe,
                "correlation": self._correlation(request.get("workflow_id"), request.get("activity_id"))}

    async def health_check(self):
        data = await asyncio.to_thread(self._invoke, {"operation": "capabilities"})
        return {key: data[key] for key in ("provider", "verified", "tools", "tool_execution_verified", "nasiko") if key in data}

    async def search(self, query, *, limit=1, workflow_id=None, activity_id=None):
        if not isinstance(query, str) or not query.strip() or len(query) > 500 or type(limit) is not int or not 1 <= limit <= 3:
            raise RetrievalError("invalid_public_search")
        return await asyncio.to_thread(self._invoke, {"operation": "search", "query": query, "limit": limit,
                                                      **self._correlation(workflow_id, activity_id)})

    async def scrape(self, url, *, workflow_id=None, activity_id=None):
        return await asyncio.to_thread(self._invoke, {"operation": "scrape", "url": _public_url(url),
                                                      **self._correlation(workflow_id, activity_id)})
