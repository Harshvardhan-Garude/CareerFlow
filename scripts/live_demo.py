"""Run the real Diagrid A/B/C demonstrations with one owned worker at a time.

Requires an existing .env connection and no competing worker under the same
Dapr identity. Uses synthetic fixture data and a separate sandbox portal. Only
the subprocess created by this script is stopped. No real application is sent.
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import signal
import sqlite3
import subprocess
import sys
import time
import uuid

import httpx
from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parents[1]


def now():
    return datetime.now(timezone.utc).isoformat()


class Demo:
    def __init__(self, args):
        self.args = args
        self.base = f"http://127.0.0.1:{args.port}"
        self.directory = Path(args.data_dir or ROOT / ".local" / "live-demo" / uuid.uuid4().hex[:10]).resolve()
        self.directory.mkdir(parents=True, exist_ok=True)
        self.output = Path(args.output or self.directory / "verification.json").resolve()
        self.output.parent.mkdir(parents=True, exist_ok=True)
        self.process = None
        self.worker_pid = None
        self.generation = 0
        self.logs = []
        self.report = {"started_at": now(), "provider": "LIVE_DIAGRID", "effects": "SANDBOX",
                       "candidate_and_jobs": "FIXTURE", "model_calls": 0, "model_tokens": None,
                       "requests": [], "workers": [], "scenarios": {}, "completed": False}
        settings = {k: v for k, v in dotenv_values(args.env_file).items() if v is not None}
        self.env = {**os.environ, **settings,
                    "CAREERFLOW_WORKFLOW_MODE": "diagrid", "CAREERFLOW_DATA_DIR": str(self.directory),
                    "CAREERFLOW_DEMO": "true", "CAREERFLOW_ALLOW_CRASH": "1",
                    "CAREERFLOW_REFERRAL_SECONDS": str(args.referral_seconds),
                    "CAREERFLOW_FOLLOWUP_SECONDS": str(args.followup_seconds),
                    "CAREERFLOW_MEMORY_MODE": "relate", "PYTHONUNBUFFERED": "1"}
        missing = [key for key in ("DAPR_API_TOKEN", "DAPR_HTTP_ENDPOINT", "DAPR_GRPC_ENDPOINT") if not self.env.get(key)]
        if missing:
            raise RuntimeError("Missing connection names: " + ", ".join(missing))

    def save(self):
        self.output.write_text(json.dumps(self.report, indent=2), encoding="utf-8")

    def request(self, method, path, payload=None):
        start = time.perf_counter()
        entry = {"at": now(), "method": method, "path": path}
        try:
            with httpx.Client(timeout=45, trust_env=False) as client:
                result = client.request(method, self.base + path, json=payload,
                                        headers={"X-CareerFlow": "1"})
            entry["status"] = result.status_code
            result.raise_for_status()
            return result.json()
        except Exception as exc:
            entry["error_type"] = type(exc).__name__
            raise
        finally:
            entry["duration_ms"] = round((time.perf_counter() - start) * 1000, 2)
            self.report["requests"].append(entry)

    def health(self):
        try:
            with httpx.Client(timeout=2, trust_env=False) as client:
                response = client.get(self.base + "/api/health")
                return response.json() if response.status_code == 200 else None
        except (httpx.HTTPError, ValueError):
            return None

    def boot(self):
        if self.health():
            raise RuntimeError(f"Port {self.args.port} is already serving an app; refusing to replace it")
        self.generation += 1
        stdout = self.directory / f"worker-{self.generation}.stdout.log"
        stderr = self.directory / f"worker-{self.generation}.stderr.log"
        out, err = stdout.open("wb"), stderr.open("wb")
        self.logs.extend([out, err])
        self.process = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "careerflow.api:app", "--host", "127.0.0.1", "--port", str(self.args.port)],
            cwd=ROOT, env=self.env, stdout=out, stderr=err,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        deadline = time.monotonic() + 120
        while time.monotonic() < deadline:
            health = self.health()
            if health:
                assert health["workflow_mode"] == "diagrid", health
                self.worker_pid = health["pid"]
                self.report["workers"].append({"generation": self.generation, "pid": self.worker_pid,
                                                "started_at": now(), "stdout": stdout.name, "stderr": stderr.name})
                self.save()
                return
            if self.process.poll() is not None and self.process.returncode:
                raise RuntimeError(f"Worker startup failed ({self.process.returncode}); inspect {stderr}")
            time.sleep(1)
        raise TimeoutError(f"Worker not ready; inspect {stderr}")

    def stop_owned_worker(self, reason):
        # Health was obtained after checking the port was unused and launching
        # this worker. Verify its PID again so a replacement is never stopped.
        health = self.health()
        if health and health["pid"] != self.worker_pid:
            raise RuntimeError("Worker PID changed unexpectedly; refusing to stop it")
        if health:
            os.kill(self.worker_pid, signal.SIGTERM)
            self.report["workers"][-1].update(stopped_at=now(), stop_reason=reason)
        deadline = time.monotonic() + 15
        while self.health() and time.monotonic() < deadline:
            time.sleep(.3)
        if self.health():
            raise RuntimeError("Owned worker did not exit")
        if self.process:
            try:
                self.process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                pass

    def wait_app(self, app_id, predicate, description, timeout=90):
        deadline = time.monotonic() + timeout
        last = None
        while time.monotonic() < deadline:
            last = self.request("GET", f"/api/applications/{app_id}")
            if predicate(last):
                return last
            time.sleep(.6)
        raise TimeoutError(f"Timed out waiting for {description}; last state={last.get('state') if last else None}")

    def wait_complete(self, app_id, timeout=45):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            timeline = self.request("GET", f"/api/applications/{app_id}/timeline")
            if timeline["workflow"].get("runtime_status") == "COMPLETED":
                return timeline
            time.sleep(.5)
        raise TimeoutError("Diagrid workflow did not complete")

    def start_app(self, job):
        return self.request("POST", f"/api/jobs/{job}/start", {})["application"]

    def event(self, app, name, payload):
        return self.request("POST", f"/api/applications/{app['id']}/events", {"name": name, "payload": payload})

    def approve(self, app):
        return self.event(app, "approval", {"version": app["version"], "approved": True, "event_id": "approval-" + app["id"]})

    def respond(self, app):
        self.event(app, "response", {"id": "reply-" + app["id"], "type": "interview",
                                    "source": "SANDBOX", "message": "Synthetic recruiter response before follow-up"})
        return self.wait_app(app["id"], lambda x: x["state"] == "INTERVIEWING", "recruiter response")

    def receipt_count(self, app):
        with sqlite3.connect(self.directory / "sandbox-portal.sqlite") as db:
            return db.execute("SELECT COUNT(*) FROM receipts WHERE idempotency_key=?",
                              ("careerflow:sandbox:" + app["id"],)).fetchone()[0]

    def run(self):
        try:
            self.boot()
            self.request("POST", "/api/discover", {"provider": "fixture"})
            print("A: Ranking scarce application slots and running baseline", flush=True)
            jobs = ["google-backend", "google-ml", "google-platform"]
            with ThreadPoolExecutor(max_workers=3) as pool:
                apps = list(pool.map(self.start_app, jobs))
            best = next(x for x in apps if x["job_id"] == "google-backend")
            best = self.wait_app(best["id"], lambda x: x["state"] == "AWAITING_APPROVAL", "best slot approval")
            held = [self.wait_app(x["id"], lambda a: a["state"] == "HELD", "competing role hold")
                    for x in apps if x["id"] != best["id"]]
            self.approve(best)
            applied = self.wait_app(best["id"], lambda x: x["state"] == "APPLIED", "baseline sandbox receipt")
            assert self.receipt_count(applied) == 1
            # Repeated start attaches to existing application/workflow; it cannot consume a new slot.
            assert self.start_app("google-backend")["workflow_id"] == applied["workflow_id"]
            after_response = self.respond(applied)
            baseline_timeline = self.wait_complete(applied["id"])
            self.report["scenarios"]["A"] = {"result": "passed", "workflow_id": applied["workflow_id"],
                "application_id": applied["id"], "held_job_ids": [x["job_id"] for x in held],
                "new_submission_count": 1, "prior_fixture_applications": 2, "limit": 3,
                "receipt": applied["receipt"], "timeline": baseline_timeline,
                "response_state": after_response["state"], "followup_status": after_response["followup_status"]}
            self.save()

            print("B: Restarting owned worker during a real durable referral timer", flush=True)
            referral = self.start_app("relay-backend")
            referral = self.wait_app(referral["id"], lambda x: x["state"] in {"AWAITING_REFERRAL_SEND", "AWAITING_REFERRAL"}, "referral draft")
            self.event(referral, "referral_sent", {"event_id": "sent-" + referral["id"], "source": "SANDBOX"})
            waiting = self.wait_app(referral["id"], lambda x: x["state"] == "AWAITING_REFERRAL" and x.get("referral_deadline"), "persisted referral timer")
            before_pid = self.worker_pid
            self.stop_owned_worker("controlled_restart_during_referral_wait")
            self.boot()
            restored = self.request("GET", f"/api/applications/{referral['id']}")
            assert restored["workflow_id"] == waiting["workflow_id"]
            assert restored["referral_deadline"] == waiting["referral_deadline"]
            self.event(referral, "referral", {"event_id": "referral-" + referral["id"], "source": "SANDBOX", "message": "Synthetic referral confirmed"})
            ready = self.wait_app(referral["id"], lambda x: x["state"] == "AWAITING_APPROVAL", "referral approval")
            self.approve(ready)
            referred = self.wait_app(referral["id"], lambda x: x["state"] == "APPLIED", "referred submission")
            self.respond(referred)
            referral_timeline = self.wait_complete(referral["id"])
            evaluations = [e for e in referral_timeline["events"] if e["event"] == "activity_started" and e["details"].get("activity") == "evaluate"]
            assert len(evaluations) == 1, "Completed assessment repeated after restart"
            self.report["scenarios"]["B"] = {"result": "passed", "workflow_id": referred["workflow_id"],
                "before_pid": before_pid, "after_pid": self.worker_pid, "deadline": waiting["referral_deadline"],
                "assessment_executions": len(evaluations), "referral_status": referred["referral_status"],
                "timeline": referral_timeline}
            self.save()

            print("C: Self-crash after sandbox acceptance, then automatic receipt reconciliation", flush=True)
            crash = self.start_app("seedling-api")
            crash = self.wait_app(crash["id"], lambda x: x["state"] == "AWAITING_APPROVAL", "crash scenario approval")
            self.request("POST", f"/api/applications/{crash['id']}/arm-crash", {})
            before_pid = self.worker_pid
            try:
                self.approve(crash)
            except httpx.HTTPError:
                # Worker can crash after accepting the event but before its HTTP reply.
                pass
            deadline = time.monotonic() + 60
            while self.health() and time.monotonic() < deadline:
                time.sleep(.5)
            if self.health():
                raise RuntimeError("Worker did not self-crash; refusing to stop it manually")
            self.report["workers"][-1].update(stopped_at=now(), stop_reason="self_crash_after_portal_acceptance")
            assert self.receipt_count(crash) == 1, "Portal must contain exactly one receipt before recovery"
            self.boot()
            recovered = self.wait_app(crash["id"], lambda x: x["state"] == "APPLIED", "automatic submission reconciliation")
            assert recovered["workflow_id"] == crash["workflow_id"]
            assert recovered.get("reconciled") is True
            assert self.receipt_count(recovered) == 1
            self.respond(recovered)
            crash_timeline = self.wait_complete(crash["id"])
            attempts = [e for e in crash_timeline["events"] if e["event"] == "activity_started" and e["details"].get("activity") == "submit"]
            assert len(attempts) == 2
            self.report["scenarios"]["C"] = {"result": "passed", "workflow_id": recovered["workflow_id"],
                "before_pid": before_pid, "after_pid": self.worker_pid, "submission_activity_attempts": len(attempts),
                "sandbox_submissions": self.receipt_count(recovered), "receipt": recovered["receipt"],
                "reconciled": recovered["reconciled"], "timeline": crash_timeline}
            self.report["completed"] = True
            self.report["finished_at"] = now()
            print(f"Verified A/B/C. Evidence: {self.output}", flush=True)
        except Exception as exc:
            self.report["failure"] = {"type": type(exc).__name__, "message": str(exc), "at": now()}
            raise
        finally:
            if not self.args.keep_running:
                self.stop_owned_worker("demo_finished")
            self.save()
            for handle in self.logs:
                handle.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env-file", default=str(ROOT / ".env"))
    parser.add_argument("--port", type=int, default=8011)
    parser.add_argument("--data-dir")
    parser.add_argument("--output")
    parser.add_argument("--referral-seconds", type=int, default=45)
    parser.add_argument("--followup-seconds", type=int, default=45)
    parser.add_argument("--keep-running", action="store_true")
    args = parser.parse_args()
    Demo(args).run()


if __name__ == "__main__":
    main()
