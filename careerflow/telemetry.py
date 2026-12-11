"""Local measured telemetry. Paid models and retrieval use dedicated guarded providers.

Adapters are deliberately unavailable without explicit settings. Their presence is
not evidence of a hosted Nasiko deployment or a verified dashboard trace.
"""
from __future__ import annotations

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import threading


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
