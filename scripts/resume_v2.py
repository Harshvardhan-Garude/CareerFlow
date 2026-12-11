"""Reopen existing V2 live state; never schedule a demo or create a fresh ledger.

From the repository: .venv/Scripts/python.exe scripts/resume_v2.py
Default dashboard: http://127.0.0.1:8010/v2. Stop the existing owned worker first;
one durable-agent worker may be connected at a time, including on other ports.
Use --check for local validation only. Tokens are loaded from .env, never printed.

Native pending work resumes when the worker reconnects. This launcher sends no
workflow/event/provider request itself; later user actions or already pending
activities remain subject to the existing shared model budget and approvals.
"""
from __future__ import annotations

import argparse
from contextlib import closing
import os
from pathlib import Path
import socket
import sqlite3
import sys

from dotenv import dotenv_values


ROOT = Path(__file__).resolve().parents[1]
LEDGER = ROOT / ".local/private/llm-budget.sqlite3"


def existing_environment(args):
    directory = Path(args.data_dir)
    directory = (directory if directory.is_absolute() else ROOT / directory).resolve()
    env_path = Path(args.env_file)
    env_path = (env_path if env_path.is_absolute() else ROOT / env_path).resolve()
    required = {
        "connection configuration": env_path,
        "V1 database": directory / "careerflow.sqlite",
        "sandbox receipt database": directory / "sandbox-portal.sqlite",
        "V1 workflow database": directory / "workflow-events.sqlite3",
        "V2 database": directory / "v2-private/v2.sqlite3",
        "V2 workflow database": directory / "v2-private/v2-workflows.sqlite3",
        "shared model ledger": LEDGER,
    }
    for label, path in required.items():
        if not path.is_file() or path.stat().st_size == 0:
            raise ValueError(f"Existing {label} is required; no fresh state will be created")
    # Read only safe counters, never candidate records, messages or artifacts.
    with closing(sqlite3.connect(f"{required['V2 workflow database'].as_uri()}?mode=ro", uri=True)) as db:
        if db.execute("SELECT COUNT(*) FROM runs WHERE mode='diagrid'").fetchone()[0] < 1:
            raise ValueError("Existing Diagrid V2 workflow records are required")
        if db.execute("SELECT COUNT(*) FROM runs WHERE mode!='diagrid'").fetchone()[0]:
            raise ValueError("This launcher requires an existing Diagrid-only data directory")
    with closing(sqlite3.connect(f"{LEDGER.as_uri()}?mode=ro", uri=True)) as db:
        if db.execute("SELECT COUNT(*) FROM requests").fetchone()[0] < 1:
            raise ValueError("The existing shared ledger must contain prior attempts")
        if db.execute("SELECT COUNT(*) FROM requests WHERE state IN ('RESERVED','UNKNOWN')").fetchone()[0]:
            raise ValueError("Unresolved model outcomes require reconciliation before reconnecting")
    values = {key: value for key, value in dotenv_values(env_path).items() if value is not None}
    environment = {**os.environ, **values}
    if environment.get("DAPR_APP_ID", "durable-agent") != "durable-agent":
        raise ValueError("The existing connection must use durable-agent")
    missing = [key for key in ("DAPR_API_TOKEN", "DAPR_HTTP_ENDPOINT", "DAPR_GRPC_ENDPOINT")
               if not environment.get(key)]
    if missing:
        raise ValueError("Missing connection settings: " + ", ".join(missing))
    # Match the completed V2 harness, preserving provider/cache identities and
    # the same global ledger. Deliberate crash injection is disabled on reopen.
    environment.update(
        DAPR_APP_ID="durable-agent", CAREERFLOW_WORKFLOW_MODE="diagrid",
        CAREERFLOW_DATA_DIR=str(directory), CAREERFLOW_V2_DATA_DIR=str(directory / "v2-private"),
        CAREERFLOW_MEMORY_MODE="relate", CAREERFLOW_DEMO="true", CAREERFLOW_ALLOW_CRASH="0",
        CAREERFLOW_REFERRAL_SECONDS="90", CAREERFLOW_FOLLOWUP_SECONDS="90",
        CAREERFLOW_LLM_PROVIDER="openai", CAREERFLOW_LLM_MAX_OUTPUT_TOKENS="1200",
        PYTHONUNBUFFERED="1",
    )
    return environment


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", default=".local/live-v2/milestone-a")
    parser.add_argument("--env-file", default=".env")
    parser.add_argument("--port", type=int, default=8010)
    parser.add_argument("--check", action="store_true", help="Validate existing files/settings/port without starting a worker")
    args = parser.parse_args(argv)
    if not 1 <= args.port <= 65535:
        parser.error("Port must be between 1 and 65535")
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        environment = existing_environment(args)
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        try:
            listener.bind(("127.0.0.1", args.port))
        except OSError:
            raise ValueError(f"Loopback port {args.port} is occupied or unavailable; no worker started") from None
        if args.check:
            print("Existing V2 state, shared ledger and loopback port validated. No worker started.")
            return
        # Keep the bound socket to avoid a check/start race, and run foreground
        # in this process. Uvicorn never starts a second process or reload loop.
        os.environ.update(environment)
        os.chdir(ROOT)
        sys.path.insert(0, str(ROOT))
        import uvicorn
        print(f"Resuming durable-agent at http://127.0.0.1:{args.port}/v2", flush=True)
        server = uvicorn.Server(uvicorn.Config("careerflow.api:app", host="127.0.0.1", port=args.port,
                                               workers=1, access_log=False))
        server.run(sockets=[listener])
    except (ValueError, sqlite3.DatabaseError, OSError) as exc:
        parser.exit(1, f"Resume refused: {exc}\n")
    finally:
        listener.close()


if __name__ == "__main__":
    main()
