"""Local authenticated CLI boundary to the isolated public Nasiko researcher.

No credential files are read here. The CLI owns its authentication. Direct
Firecrawl and OpenAI are deliberately not fallbacks for this provider.
"""
from __future__ import annotations

import asyncio
import json
import hashlib
import os
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess

from .retrieval import RetrievalError, _public_url


class NasikoResearchClient:
    def __init__(self, cli_path=None, agent="careerflow-research", *, runner=None, data_dir=None):
        if agent != "careerflow-research":
            raise RetrievalError("unsupported_hosted_agent")
        self.agent = agent
        self.cli_path = str(cli_path) if cli_path else shutil.which("nasiko")
        if not self.cli_path and os.name == "nt":
            candidate = Path(os.environ.get("LOCALAPPDATA", "")) / "Programs/nasiko/nasiko.exe"
            if candidate.is_file():
                self.cli_path = str(candidate)
        self._runner = runner or subprocess.run
        self.journal = Path(data_dir) / "nasiko-requests.sqlite3" if data_dir else Path(__file__).resolve().parents[1] / ".local/nasiko/requests.sqlite3"

    def status(self):
        path = Path(__file__).resolve().parents[1] / ".local/integration-checks/nasiko-live.json"
        try:
            evidence = json.loads(path.read_text(encoding="utf-8")) if path.stat().st_size <= 65536 else {}
            if not isinstance(evidence, dict):evidence = {}
        except (OSError, ValueError):
            evidence = {}
        checks = evidence.get("checks", {})
        search_verified = isinstance(checks, dict) and isinstance(checks.get("search"), dict) and checks["search"].get("verified") is True
        scrape_verified = isinstance(checks, dict) and isinstance(checks.get("scrape"), dict) and checks["scrape"].get("verified") is True
        return {"provider": "nasiko-hosted", "agent": self.agent,
                "configured": bool(self.cli_path), "model_free": True,
                "verification": "VERIFIED_PREVIOUSLY" if search_verified and scrape_verified else "DEPLOYED_UNVERIFIED" if evidence.get("deployment_verified") is True else "NOT_TESTED",
                "last_verified_at": evidence.get("checked_at"), "current_health": "NOT_CHECKED",
                "deployment_verified_previously": evidence.get("deployment_verified") is True,
                "search_verified_previously": search_verified, "scrape_verified_previously": scrape_verified,
                "sessions_verified_previously": evidence.get("sessions_verified") is True,
                "traces_verified_previously": evidence.get("traces_verified") is True,
                "durable_discovery_verified_previously": evidence.get("durable_discovery_verified") is True,
                "replay_protection": "persistent request journal; unresolved outcomes block fresh invocation",
                "direct_fallback": False}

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
        # Persist the intent before a credit-consuming hosted request. A worker
        # crash leaves an unresolved barrier; replay cannot create a second chat.
        if not (request.get("workflow_id") and request.get("activity_id")):
            return self._execute(request)
        key = hashlib.sha256(json.dumps(request, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        self.journal.parent.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(self.journal, timeout=30)
        try:
            db.execute("CREATE TABLE IF NOT EXISTS requests (id TEXT PRIMARY KEY, state TEXT NOT NULL, session_id TEXT, result TEXT, error TEXT, request TEXT)")
            if "request" not in {row[1] for row in db.execute("PRAGMA table_info(requests)")}:
                db.execute("ALTER TABLE requests ADD COLUMN request TEXT")
            with db:
                inserted = db.execute("INSERT OR IGNORE INTO requests(id,state,request) VALUES (?, 'IN_FLIGHT', ?)", (key, json.dumps(request))).rowcount
                previous = db.execute("SELECT state,result FROM requests WHERE id=?", (key,)).fetchone()
            if not inserted:
                if previous[0] == "COMPLETE":
                    result = json.loads(previous[1])
                    return {**result, "cache_hit": True}
                raise RetrievalError("nasiko_outcome_unknown")
            try:
                result = self._execute(request, journal_key=key)
                result["nasiko"] = {**result.get("nasiko", {}), "request_key": key}
                with db:
                    db.execute("UPDATE requests SET state='COMPLETE',result=?,error=NULL WHERE id=?", (json.dumps(result), key))
                return result
            except Exception as exc:
                with db:
                    if isinstance(exc, RetrievalError) and exc.code == "nasiko_cli_unavailable":
                        # OSError launching the executable proves no child ran.
                        db.execute("DELETE FROM requests WHERE id=?", (key,))
                    else:
                        db.execute("UPDATE requests SET state='UNKNOWN',error=? WHERE id=?", (getattr(exc, "code", "unknown"), key))
                raise
        finally:
            db.close()

    def _execute(self, request, journal_key=None, history_session=None):
        if not self.cli_path:
            raise RetrievalError("nasiko_cli_unavailable")
        arguments = [self.cli_path, "chat", "--agent", self.agent, "--new",
                     "CAREERFLOW_PUBLIC_REQUEST=" + json.dumps(request, separators=(",", ":"))]
        if history_session:
            arguments = [self.cli_path, "history", history_session]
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
        preallocated = None
        try:
            if journal_key:
                creation = self._runner([self.cli_path, "create-session", "--agent", self.agent], **kwargs)
                found = re.fullmatch(r"\s*(ses_[A-Za-z0-9_-]{1,100})\s*", creation.stdout)
                if creation.returncode or not found:
                    raise RetrievalError("nasiko_session_creation_failed")
                preallocated = found.group(1)
                db = sqlite3.connect(self.journal, timeout=30)
                try:
                    with db:db.execute("UPDATE requests SET session_id=? WHERE id=?", (preallocated, journal_key))
                finally:db.close()
                arguments = [self.cli_path, "chat", "--agent", self.agent, "--session-id", preallocated,
                             "CAREERFLOW_PUBLIC_REQUEST=" + json.dumps(request, separators=(",", ":"))]
            completed = self._runner(arguments, **kwargs)
        except subprocess.TimeoutExpired:
            raise RetrievalError("nasiko_outcome_unknown") from None
        except OSError:
            raise RetrievalError("nasiko_cli_unavailable") from None
        # Never expose the CLI's raw diagnostic stream: it can contain account
        # identifiers or deployment URLs. A nonzero result is not retried.
        if completed.returncode:
            raise RetrievalError("nasiko_request_failed")
        session = re.search(r"\bsession: (ses_[A-Za-z0-9_-]{1,100})\b", completed.stderr)
        if journal_key and session:
            db = sqlite3.connect(self.journal, timeout=30)
            try:
                with db:db.execute("UPDATE requests SET session_id=? WHERE id=?", (session.group(1), journal_key))
            finally:db.close()
        # Some platform/CLI versions save the artifact but omit it from the SSE
        # display. Read only the exact freshly-created session; never resend the
        # request or inspect another session to reconstruct a missing result.
        if preallocated or '"research"' not in completed.stdout:
            if preallocated or session:
                try:
                    history = self._runner([self.cli_path, "history", preallocated or session.group(1)], **kwargs)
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
        result_session = (result.get("nasiko") or {}).get("session_id")
        if journal_key and isinstance(result_session, str) and re.fullmatch(r"ses_[A-Za-z0-9_-]{1,100}", result_session):
            db = sqlite3.connect(self.journal, timeout=30)
            try:
                with db:db.execute("UPDATE requests SET session_id=? WHERE id=?", (result_session, journal_key))
            finally:db.close()
        data = result["research"]
        if data.get("error_code"):
            allowed = {"approval_required", "connector_authorization_required", "authorized_traceparent_required",
                       "gateway_authentication_failed", "incomplete_gateway_configuration", "invalid_gateway_endpoint",
                       "authentication_failed", "authorization_failed", "tool_blocked", "tool_not_granted",
                       "unsupported_tool_schema", "tool_error", "timeout", "provider_error", "tool_discovery_failed"}
            raise RetrievalError(data["error_code"] if data["error_code"] in allowed else "nasiko_research_failed")
        metadata = result.get("nasiko") or {}
        safe = {"agent": self.agent, "state": metadata.get("state"), "model_calls": 0}
        if isinstance(metadata.get("version"), str) and re.fullmatch(r"\d+\.\d+\.\d+", metadata["version"]):
            safe["version"] = metadata["version"]
        for key, pattern in (("session_id", r"[A-Za-z0-9_-]{1,100}"), ("trace_id", r"[0-9a-f]{32}")):
            if isinstance(metadata.get(key), str) and re.fullmatch(pattern, metadata[key]):
                safe[key] = metadata[key]
        return {**data, "provider": "nasiko-hosted", "nasiko": safe,
                "correlation": self._correlation(request.get("workflow_id"), request.get("activity_id"))}

    async def reconcile(self, request_key):
        """Read a known session only. Missing session IDs remain unresolved."""
        if not isinstance(request_key, str) or not re.fullmatch(r"[0-9a-f]{64}", request_key):
            raise RetrievalError("invalid_request_key")
        return await asyncio.to_thread(self._reconcile, request_key)

    def _reconcile(self, key):
        if not self.journal.is_file():
            raise RetrievalError("nasiko_outcome_unknown")
        db = sqlite3.connect(self.journal, timeout=30)
        try:
            row = db.execute("SELECT state,session_id,result,request FROM requests WHERE id=?", (key,)).fetchone()
            if not row:
                raise RetrievalError("nasiko_outcome_unknown")
            if row[0] == "COMPLETE":
                return {**json.loads(row[2]), "cache_hit": True}
            if not row[1] or not row[3]:
                raise RetrievalError("nasiko_outcome_unknown")
            result = self._execute(json.loads(row[3]), history_session=row[1])
            result["nasiko"] = {**result.get("nasiko", {}), "request_key": key}
            with db:db.execute("UPDATE requests SET state='COMPLETE',result=?,error=NULL WHERE id=?", (json.dumps(result), key))
            return result
        finally:
            db.close()

    async def health_check(self):
        data = await asyncio.to_thread(self._invoke, {"operation": "capabilities"})
        return {key: data[key] for key in ("provider", "verified", "tools", "available_operations", "catalog_tool_count", "metadata_search_available",
                                          "status", "duration_ms", "tool_execution_verified", "nasiko") if key in data}

    async def search(self, query, *, limit=1, workflow_id=None, activity_id=None):
        if not isinstance(query, str) or not query.strip() or len(query) > 500 or type(limit) is not int or not 1 <= limit <= 3:
            raise RetrievalError("invalid_public_search")
        return await asyncio.to_thread(self._invoke, {"operation": "search", "query": query, "limit": limit,
                                                      **self._correlation(workflow_id, activity_id)})

    async def scrape(self, url, *, workflow_id=None, activity_id=None):
        return await asyncio.to_thread(self._invoke, {"operation": "scrape", "url": _public_url(url),
                                                      **self._correlation(workflow_id, activity_id)})
