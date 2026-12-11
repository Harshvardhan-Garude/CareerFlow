"""Durable Dapr orchestration and an explicitly local, persisted development runner.

Only activities perform database/tool work. The Dapr generator uses recorded
activity results, external events, and engine time; it never sleeps or reads SQL.
The local runner is a development simulator, not a claim of Diagrid durability.
"""
from __future__ import annotations

import json
import logging
import os
import sqlite3
import threading
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

log = logging.getLogger("careerflow.workflow")
WORKFLOW_NAME = "careerflow.application.v1"
ALLOWED_EVENTS = frozenset({"referral_sent", "referral", "approval", "response"})
STOP_STRATEGIES = {"HOLD", "SKIP", "NEEDS_REVIEW"}


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def iso(value: datetime) -> str:
    return value.replace(tzinfo=value.tzinfo or timezone.utc).astimezone(timezone.utc).isoformat()


def parsed(value: str) -> datetime:
    stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
    return stamp.replace(tzinfo=stamp.tzinfo or timezone.utc)


class WorkflowEngine:
    """One engine per process and app identity; do not use uvicorn reload/workers.

    HTTP handlers may call ``start`` and ``event`` from a thread pool. In LOCAL
    mode call ``tick`` periodically (or explicitly in tests). In DIAGRID mode
    engine timers and events resume a restarted worker without any tick/request.
    """

    allowed_events = ALLOWED_EVENTS

    def __init__(self, service, mode="diagrid", referral_seconds=172800,
                 followup_seconds=604800, demo=False, data_dir=None, registration_callback=None):
        if mode not in {"diagrid", "local"}:
            raise ValueError("Workflow mode must be diagrid or local")
        if referral_seconds <= 0 or followup_seconds <= 0:
            raise ValueError("Waiting periods must be positive")
        if not demo and (referral_seconds < 172800 or followup_seconds < 60):
            raise ValueError("Accelerated timers require explicit demo=True")
        self.service = service
        self.mode = mode
        self.referral_seconds = float(referral_seconds)
        self.followup_seconds = float(followup_seconds)
        self.demo = demo
        self.runtime = None
        self.client = None
        self.started = False
        self.registration_callback = registration_callback
        self._lock = threading.RLock()
        root = Path(data_dir or getattr(service, "data_dir", ".local/data"))
        root.mkdir(parents=True, exist_ok=True)
        self.path = root / "workflow-events.sqlite3"
        with self._db() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS runs (
                  app_id TEXT PRIMARY KEY, workflow_id TEXT NOT NULL UNIQUE,
                  mode TEXT NOT NULL, phase TEXT NOT NULL, deadline TEXT,
                  updated_at TEXT NOT NULL, last_error TEXT);
                CREATE TABLE IF NOT EXISTS events (
                  sequence INTEGER PRIMARY KEY AUTOINCREMENT,
                  app_id TEXT NOT NULL, name TEXT NOT NULL, payload TEXT NOT NULL,
                  event_key TEXT, consumed INTEGER NOT NULL DEFAULT 0,
                  delivered INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL);
                CREATE UNIQUE INDEX IF NOT EXISTS event_key_unique
                  ON events(app_id, name, event_key) WHERE event_key IS NOT NULL;
            """)

    @contextmanager
    def _db(self):
        db = sqlite3.connect(self.path, timeout=30)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA journal_mode=WAL")
        try:
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    def _run(self, app_id):
        with self._db() as db:
            row = db.execute("SELECT * FROM runs WHERE app_id=?", (app_id,)).fetchone()
        return dict(row) if row else None

    def _phase(self, app_id, phase, deadline=None, error=None):
        with self._db() as db:
            db.execute("UPDATE runs SET phase=?,deadline=?,updated_at=?,last_error=? WHERE app_id=?",
                       (phase, deadline, iso(utcnow()), error, app_id))

    def start_worker(self):
        if self.started:
            return
        if self.mode == "diagrid":
            missing = [key for key in ("DAPR_GRPC_ENDPOINT", "DAPR_HTTP_ENDPOINT", "DAPR_API_TOKEN")
                       if not os.environ.get(key)]
            if missing:
                raise RuntimeError("DIAGRID mode requires: " + ", ".join(missing))
            self._configure_dapr()
            if self.registration_callback:
                self.registration_callback(self.runtime, self.client)
            self.runtime.start()
        self.started = True
        # Existing Diagrid instances resume from the engine without scheduling.
        # Re-send only an event whose initial send did not return successfully.
        if self.mode == "diagrid":
            self._flush_events()
        with self._db() as db:
            prior_runs = [dict(row) for row in db.execute("SELECT * FROM runs WHERE mode=?", (self.mode,))]
        for run in prior_runs:
            app = self.service.get_application(run["app_id"])
            if app["state"] in {"CLOSED", "REJECTED", "OFFER"}:
                continue
            self.service.audit(run["app_id"], "worker_reconnected", {
                "workflow_id": run["workflow_id"], "pid": os.getpid(),
                "mode": "LIVE" if self.mode == "diagrid" else "LOCAL",
                "state": app["state"]})
        log.info("workflow_worker_started mode=%s pid=%s", self.mode.upper(), os.getpid())

    def stop_worker(self):
        if self.runtime and self.started:
            self.runtime.shutdown()
        self.started = False

    def start(self, application: dict) -> str:
        app_id, workflow_id = application["id"], application["workflow_id"]
        with self._lock:
            existing = self._run(app_id)
            if existing and existing["mode"] != self.mode:
                raise ValueError("Application already belongs to a different workflow mode")
            with self._db() as db:
                db.execute("INSERT OR IGNORE INTO runs VALUES(?,?,?,?,?,?,NULL)",
                           (app_id, workflow_id, self.mode, "EVALUATE", None, iso(utcnow())))
            if self.mode == "diagrid":
                if not self.started:
                    raise RuntimeError("Diagrid worker has not started")
                if existing and existing["phase"] != "EVALUATE":
                    return workflow_id
                current = self.client.get_workflow_state(workflow_id)
                if current is None:
                    self.client.schedule_new_workflow(
                        self._orchestrator, instance_id=workflow_id,
                        input={"app_id": app_id, "referral_seconds": self.referral_seconds,
                               "followup_seconds": self.followup_seconds, "demo": self.demo})
                    self.service.audit(app_id, "workflow_scheduled", {
                        "workflow_id": workflow_id, "mode": "LIVE", "pid": os.getpid()})
                self._phase(app_id, "SCHEDULED")
            elif existing is None:
                self.service.audit(app_id, "workflow_scheduled", {
                    "workflow_id": workflow_id, "mode": "LOCAL", "pid": os.getpid()})
                self.tick()
        return workflow_id

    def event(self, app_id: str, name: str, payload: dict | None = None):
        if name not in ALLOWED_EVENTS:
            raise ValueError("Unsupported workflow event")
        application = self.service.get_application(app_id)
        run = self._run(app_id)
        if not run:
            raise ValueError("Start the application workflow before sending an event")
        payload = dict(payload or {})
        if name == "approval" and not isinstance(payload.get("version"), int):
            raise ValueError("Approval must specify the reviewed integer version")
        if name == "approval" and not isinstance(payload.get("approved"), bool):
            raise ValueError("Approval must explicitly specify approved=true or false")
        # Commit incoming recruiter information before acknowledging it. A
        # timer may have won its race just before this HTTP event arrived; Dapr
        # would then discard the event when that workflow completes. Domain
        # ingestion is idempotent, and follow_up reads the cancellation flag.
        # The workflow event still wakes the durable wait when it is active.
        if name == "response":
            payload["id"] = payload.get("id") or payload.get("event_id") or "response-" + uuid.uuid4().hex
            self.service.record_response(app_id, payload)
        event_key = payload.get("event_id") or payload.get("id")
        with self._db() as db:
            cursor = db.execute(
                "INSERT OR IGNORE INTO events(app_id,name,payload,event_key,created_at) VALUES(?,?,?,?,?)",
                (app_id, name, json.dumps(payload), event_key, iso(utcnow())))
            sequence = cursor.lastrowid if cursor.rowcount else None
        if sequence is not None:
            self.service.audit(app_id, "external_event_received", {
                "name": name, "event_sequence": sequence, "workflow_id": application["workflow_id"],
                "source": payload.get("source", "SANDBOX"), "mode": self.mode.upper()})
        if self.mode == "diagrid":
            self._flush_events(app_id)
        else:
            self.tick()
        return self.service.get_application(app_id)

    def reconsider(self, app_id: str) -> dict:
        """Explicitly deliberate again after corrected policy/history, never recovery.

        A new workflow ID is intentional here. Existing waiting/submitting runs
        cannot be replaced, and old buffered approvals cannot authorize new work.
        """
        with self._lock:
            app = self.service.get_application(app_id)
            if app["state"] not in {"HELD", "NEEDS_REVIEW"}:
                raise ValueError("Only held or needs-review opportunities can be reconsidered")
            run = self._run(app_id)
            if not run or run["mode"] != self.mode:
                raise ValueError("No matching completed workflow to reconsider")
            if self.mode == "diagrid":
                if not self.client:
                    raise ValueError("Connect the Diagrid worker before reconsidering")
                state = self.client.get_workflow_state(run["workflow_id"])
                if not state or state.runtime_status.name != "COMPLETED":
                    raise ValueError("Wait for the existing Diagrid workflow to complete")
            elif run["phase"] != "COMPLETE":
                raise ValueError("Wait for the existing local simulation to complete")
            old_workflow_id = app["workflow_id"]
            reconsidered = self.service.reconsider(app_id)
            if reconsidered["workflow_id"] == old_workflow_id:
                raise ValueError("Reconsideration must allocate a new decision workflow")
            with self._db() as db:
                db.execute("UPDATE events SET consumed=1,delivered=1 WHERE app_id=?", (app_id,))
                db.execute("UPDATE runs SET workflow_id=?,phase='EVALUATE',deadline=NULL,last_error=NULL,updated_at=? WHERE app_id=?",
                           (reconsidered["workflow_id"], iso(utcnow()), app_id))
            self.service.audit(app_id, "workflow_reconsidered", {
                "previous_workflow_id": old_workflow_id, "workflow_id": reconsidered["workflow_id"],
                "mode": self.mode.upper(), "pid": os.getpid()})
            self.start(reconsidered)
            if self.mode == "local":
                self.service.audit(app_id, "workflow_scheduled", {
                    "workflow_id": reconsidered["workflow_id"], "mode": "LOCAL", "pid": os.getpid()})
                self.tick()
            return self.service.get_application(app_id)

    def _flush_events(self, app_id=None):
        if not self.client:
            return
        sql = "SELECT e.*,r.workflow_id FROM events e JOIN runs r ON r.app_id=e.app_id WHERE e.delivered=0 AND r.mode='diagrid'"
        params = []
        if app_id:
            sql += " AND e.app_id=?"
            params.append(app_id)
        with self._db() as db:
            events = [dict(row) for row in db.execute(sql + " ORDER BY sequence", params)]
        for event in events:
            payload = json.loads(event["payload"])
            payload.setdefault("event_id", f"event-{event['sequence']}")
            self.client.raise_workflow_event(event["workflow_id"], event["name"], data=payload)
            with self._db() as db:
                db.execute("UPDATE events SET delivered=1 WHERE sequence=?", (event["sequence"],))

    def _take(self, app_id, name):
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM events WHERE app_id=? AND name=? AND consumed=0 ORDER BY sequence LIMIT 1",
                             (app_id, name)).fetchone()
            if row:
                db.execute("UPDATE events SET consumed=1,delivered=1 WHERE sequence=?", (row["sequence"],))
        return json.loads(row["payload"]) if row else None

    def status(self, app_id):
        app = self.service.get_application(app_id)
        run = self._run(app_id)
        result = {"workflow_id": app["workflow_id"], "mode": self.mode.upper(),
                  "state": app["state"], "phase": run["phase"] if run else "NOT_STARTED",
                  "demo_timers": self.demo, "deadline": run["deadline"] if run else None}
        if self.mode == "diagrid" and self.client:
            state = self.client.get_workflow_state(app["workflow_id"])
            if state:
                result["runtime_status"] = state.runtime_status.name
                try:
                    result["phase"] = json.loads(state.serialized_custom_status or "{}")
                except (ValueError, TypeError):
                    result["phase"] = state.serialized_custom_status
        return result

    def _activity(self, name: str, app_id: str, payload=None):
        """Audits real executions only; completed Dapr activities are not invoked on replay."""
        payload = payload or {}
        timeline = self.service.timeline(app_id)
        workflow_id = self.service.get_application(app_id)["workflow_id"]
        starts = [entry for entry in timeline
                  if entry.get("event", entry.get("type")) == "activity_started"
                  and entry.get("details", {}).get("activity") == name
                  and entry.get("details", {}).get("workflow_id") == workflow_id]
        attempt = len(starts) + 1
        details = {"activity": name, "attempt": attempt, "pid": os.getpid(),
                   "workflow_id": workflow_id,
                   "mode": "LIVE" if self.mode == "diagrid" else "LOCAL"}
        if starts and starts[-1].get("details", {}).get("pid") != os.getpid():
            self.service.audit(app_id, "worker_recovery", details)
        self.service.audit(app_id, "activity_started", details)
        started = time.perf_counter()
        try:
            if name == "evaluate":
                result = self.service.evaluate(app_id)
            elif name == "prepare":
                result = self.service.prepare(app_id)
            elif name == "waiting":
                fields = dict(payload)
                state = fields.pop("state")
                current = self.service.get_application(app_id)
                if fields.get("followup_status") == "PENDING" and current.get("response_received"):
                    # An input committed between receipt and timer scheduling
                    # must not be demoted to APPLIED or have follow-up reopened.
                    result = current
                else:
                    result = self.service.set_state(app_id, state, **fields)
            elif name == "referral_sent":
                result = self.service.mark_referral_sent(app_id)
            elif name == "referral_result":
                result = self.service.referral_result(app_id, payload.get("referral"))
            elif name == "approval":
                result = self.service.approve(app_id, payload["version"], payload.get("approved", True))
            elif name == "submit":
                result = self.service.submit(app_id)
            elif name == "response":
                result = self.service.record_response(app_id, payload)
            elif name == "follow_up":
                result = self.service.follow_up(app_id)
            else:
                raise ValueError(f"Unknown activity {name}")
            details["duration_ms"] = round((time.perf_counter() - started) * 1000, 2)
            self.service.audit(app_id, "activity_completed", details)
            return {"ok": True, "application": result}
        except ValueError as exc:
            # Business rejection is not transient. Surface it and wait for fresh approval.
            details.update(error=str(exc), duration_ms=round((time.perf_counter() - started) * 1000, 2))
            self.service.audit(app_id, "activity_rejected", details)
            return {"ok": False, "error": str(exc), "application": self.service.get_application(app_id)}
        except Exception as exc:
            details.update(error=type(exc).__name__, duration_ms=round((time.perf_counter() - started) * 1000, 2))
            self.service.audit(app_id, "activity_failed", details)
            raise

    def _configure_dapr(self):
        # Lazy imports prevent Dapr's environment settings from being captured before .env loading.
        from dapr.ext.workflow import WorkflowRuntime, DaprWorkflowClient, RetryPolicy, when_any
        self.runtime = WorkflowRuntime(maximum_concurrent_activity_work_items=4,
                                       maximum_concurrent_orchestration_work_items=4)
        self.client = DaprWorkflowClient()
        retry = RetryPolicy(first_retry_interval=timedelta(seconds=1),
                            max_number_of_attempts=3, backoff_coefficient=2)
        for name in ("evaluate", "prepare", "waiting", "referral_sent", "referral_result",
                     "approval", "submit", "response", "follow_up"):
            def make_activity(activity_name):
                def activity(ctx, item):
                    return self._activity(activity_name, item["app_id"], item.get("payload"))
                return activity
            self.runtime.register_activity(make_activity(name), name=f"careerflow.{name}.v1")

        def orchestrate(ctx, item):
            app_id = item["app_id"]

            def call(name, payload=None):
                return ctx.call_activity(f"careerflow.{name}.v1",
                    input={"app_id": app_id, "payload": payload or {}}, retry_policy=retry)

            def phase(name, **fields):
                ctx.set_custom_status(json.dumps({"phase": name, "app_id": app_id, **fields}))

            phase("EVALUATING")
            evaluated = yield call("evaluate")
            app = evaluated["application"]
            if not evaluated["ok"] or app.get("strategy") in STOP_STRATEGIES:
                phase("COMPLETED", outcome=app["state"])
                return app
            prepared = yield call("prepare")
            if not prepared["ok"]:
                phase("NEEDS_REVIEW")
                return prepared
            app = prepared["application"]
            if app.get("strategy") in STOP_STRATEGIES or app["state"] in {"HELD", "CLOSED", "NEEDS_REVIEW"}:
                phase("COMPLETED", outcome=app["state"])
                return app
            if app.get("strategy") == "REFERRAL_FIRST":
                phase("AWAITING_REFERRAL_SEND")
                yield ctx.wait_for_external_event("referral_sent")
                yield call("referral_sent")
                deadline = ctx.current_utc_datetime + timedelta(seconds=item["referral_seconds"])
                phase("AWAITING_REFERRAL", deadline=iso(deadline))
                yield call("waiting", {"state": "AWAITING_REFERRAL", "referral_deadline": iso(deadline),
                                       "next_action": "Wait for referral response or durable timer"})
                referral = ctx.wait_for_external_event("referral")
                timer = ctx.create_timer(deadline)
                winner = yield when_any([referral, timer])
                if winner == referral:
                    # This SDK has no timer.cancel(). The losing timer is not
                    # awaited again, so its later firing cannot trigger an action.
                    payload = referral.get_result()
                else:
                    payload = None
                yield call("referral_result", {"referral": payload})
            while True:
                phase("AWAITING_APPROVAL")
                yield call("waiting", {"state": "AWAITING_APPROVAL", "next_action": "Review the current draft version and approve sandbox submission"})
                decision = yield ctx.wait_for_external_event("approval")
                accepted = yield call("approval", decision)
                if not accepted["ok"]:
                    continue
                if not decision.get("approved", True):
                    phase("COMPLETED", outcome="CLOSED")
                    return accepted["application"]
                phase("SUBMITTING")
                submission = yield call("submit")
                if not submission["ok"]:
                    # A changed draft may invalidate approval between activity executions.
                    if submission["application"].get("state") == "AWAITING_APPROVAL":
                        continue
                    phase("NEEDS_REVIEW")
                    return submission
                app = submission["application"]
                if app.get("state") != "APPLIED":
                    phase("NEEDS_REVIEW", outcome=app.get("state"))
                    return app
                break
            deadline = ctx.current_utc_datetime + timedelta(seconds=item["followup_seconds"])
            phase("AWAITING_RESPONSE", deadline=iso(deadline))
            yield call("waiting", {"state": "APPLIED", "followup_deadline": iso(deadline), "followup_due_at": iso(deadline),
                                   "followup_status": "PENDING", "next_action": "Wait for recruiter response or follow-up deadline"})
            response = ctx.wait_for_external_event("response")
            timer = ctx.create_timer(deadline)
            winner = yield when_any([response, timer])
            if winner == response:
                # Losing timer is discarded; response activity cancels the follow-up.
                outcome = yield call("response", response.get_result())
            else:
                outcome = yield call("follow_up")
            phase("COMPLETED", outcome=outcome["application"]["state"])
            return outcome["application"]

        self._orchestrator = orchestrate
        self.runtime.register_workflow(orchestrate, name=WORKFLOW_NAME)

    def tick(self, now: datetime | None = None):
        """Advance persisted LOCAL simulations; never claims to run cloud timers."""
        if self.mode != "local":
            return []
        now = now or utcnow()
        changed = []
        with self._lock:
            with self._db() as db:
                runs = [dict(row) for row in db.execute("SELECT * FROM runs WHERE mode='local' AND phase NOT IN ('COMPLETE','ERROR')")]
            for run in runs:
                app_id = run["app_id"]
                try:
                    for _ in range(15):
                        run = self._run(app_id)
                        phase = run["phase"]
                        if phase == "EVALUATE":
                            result = self._activity("evaluate", app_id)
                            if not result["ok"] or result["application"].get("strategy") in STOP_STRATEGIES:
                                self._phase(app_id, "COMPLETE")
                                break
                            self._phase(app_id, "PREPARE")
                        elif phase == "PREPARE":
                            result = self._activity("prepare", app_id)
                            if not result["ok"]:
                                self._phase(app_id, "ERROR", error=result["error"])
                                break
                            if result["application"].get("strategy") in STOP_STRATEGIES or result["application"]["state"] in {"HELD", "CLOSED", "NEEDS_REVIEW"}:
                                self._phase(app_id, "COMPLETE")
                                break
                            next_phase = "REFERRAL_SEND" if result["application"].get("strategy") == "REFERRAL_FIRST" else "APPROVAL"
                            self._phase(app_id, next_phase)
                        elif phase == "REFERRAL_SEND":
                            if self._take(app_id, "referral_sent") is None:
                                break
                            self._activity("referral_sent", app_id)
                            deadline = iso(now + timedelta(seconds=self.referral_seconds))
                            self._activity("waiting", app_id, {"state": "AWAITING_REFERRAL", "referral_deadline": deadline})
                            self._phase(app_id, "REFERRAL_WAIT", deadline)
                        elif phase == "REFERRAL_WAIT":
                            referral = self._take(app_id, "referral")
                            if referral is None and now < parsed(run["deadline"]):
                                break
                            self._activity("referral_result", app_id, {"referral": referral})
                            self._phase(app_id, "APPROVAL")
                        elif phase == "APPROVAL":
                            decision = self._take(app_id, "approval")
                            if decision is None:
                                break
                            result = self._activity("approval", app_id, decision)
                            if not result["ok"]:
                                continue
                            self._phase(app_id, "SUBMIT" if decision.get("approved", True) else "COMPLETE")
                        elif phase == "SUBMIT":
                            result = self._activity("submit", app_id)
                            app = result["application"]
                            if not result["ok"]:
                                self._phase(app_id, "APPROVAL" if app["state"] == "AWAITING_APPROVAL" else "ERROR", error=result["error"])
                                break
                            if app.get("state") != "APPLIED":
                                self._phase(app_id, "ERROR", error=app.get("state"))
                                break
                            deadline = iso(now + timedelta(seconds=self.followup_seconds))
                            self._activity("waiting", app_id, {"state": "APPLIED", "followup_deadline": deadline, "followup_due_at": deadline, "followup_status": "PENDING"})
                            self._phase(app_id, "FOLLOWUP_WAIT", deadline)
                        elif phase == "FOLLOWUP_WAIT":
                            response = self._take(app_id, "response")
                            if response is not None:
                                self._activity("response", app_id, response)
                            elif now >= parsed(run["deadline"]):
                                self._activity("follow_up", app_id)
                            else:
                                break
                            self._phase(app_id, "COMPLETE")
                        else:
                            break
                    changed.append(self.service.get_application(app_id))
                except Exception as exc:
                    self.service.audit(app_id, "local_tick_failed", {"error": type(exc).__name__, "pid": os.getpid()})
                    # Keep the same persisted phase for retry/reconciliation on the next tick.
                    with self._db() as db:
                        db.execute("UPDATE runs SET last_error=? WHERE app_id=?", (type(exc).__name__, app_id))
                    log.exception("Local workflow tick failed for %s", app_id)
        return changed
