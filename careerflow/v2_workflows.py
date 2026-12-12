"""Versioned, reference-only Dapr workflows and an explicit LOCAL replay runner.

The three V2 orchestrators share the existing worker. Private payloads never
enter workflow inputs, event bodies, activity results, or custom status. The
LOCAL runner persists a command journal; it is a simulator, not Diagrid.
"""
from __future__ import annotations

import json
import os
import re
import sqlite3
import threading
import time
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .workflows import iso, parsed, utcnow

WORKFLOW_NAMES = {kind: f"careerflow.{kind}.v2" for kind in ("discovery", "opportunity", "mailbox")}
STAGES = ("discovery_search", "retrieve_jd", "research_policy", "retrieve_evidence",
          "analyze_fit", "strategy", "tailor_resume", "outreach", "process_mail")
EVENTS = frozenset({"private_consent", "resume", "referral_sent", "referral_response",
                    "approval", "manual_applied", "response"})
TRANSITIONS = frozenset({"referral_wait", "referral_timeout", "approval_check",
                        "manual_applied_check", "followup_wait", "followup_due", "response_check"})
_ID = re.compile(r"[A-Za-z0-9_.:-]{1,180}\Z")
_CODE = re.compile(r"[A-Z][A-Z0-9_]{0,79}\Z")


def _identifier(value):
    if not isinstance(value, str) or not _ID.fullmatch(value):
        raise ValueError("An opaque local identifier is required")
    return value


def safe_envelope(value, run_id):
    """Validate and copy an allowlist; never serialize a full domain object."""
    if not isinstance(value, dict) or value.get("run_id") != run_id or not isinstance(value.get("ok"), bool):
        raise ValueError("Invalid activity envelope")
    status = value.get("status")
    error = value.get("error_code")
    if not isinstance(status, str) or not _CODE.fullmatch(status):
        raise ValueError("Invalid activity status")
    if error is not None and (not isinstance(error, str) or not _CODE.fullmatch(error)):
        raise ValueError("Invalid activity error code")
    ref = value.get("result_ref")
    if ref is not None:
        _identifier(ref)
    return {"ok": value["ok"], "run_id": run_id, "status": status,
            "result_ref": ref, "error_code": error}


def _activity(operation, name, **fields):
    return {"type": "activity", "operation": operation, "name": name, **fields}


class _Reassess(Exception):
    """Recorded human input requests a new assessment in the same instance."""


def plan(kind):
    while True:
        try:
            return (yield from _plan(kind))
        except _Reassess:
            # Each call remains a distinct durable boundary. Unchanged input
            # hashes reuse local artifacts; changed dependencies are refreshed.
            continue


def _plan(kind):
    """Pure generator shared by the native adapter and persisted LOCAL replay.

    A returned paid failure is never automatically retried. An explicit resume
    can re-enter the activity, whose guarded provider refuses unknown outcomes
    and whose local artifact cache reuses committed results.
    """
    def applied_event(name):
        while True:
            event = yield {"type": "event", "name": name, "phase": "AWAITING_" + name.upper()}
            result = yield _activity("event", name, event_ref=event["event_ref"])
            if result["ok"]:
                if result["status"] == "REASSESS":
                    raise _Reassess()
                return result

    def stage(name):
        while True:
            result = yield _activity("stage", name)
            if result["ok"]:
                return result
            private = "CONSENT" in (result.get("error_code") or "") or result["status"] == "BLOCKED_PRIVATE_CONSENT"
            resumed = yield from applied_event("private_consent" if private else "resume")
            if resumed["status"] == "REASSESS":
                raise _Reassess()

    if kind == "discovery":
        return (yield from stage("discovery_search"))
    if kind == "mailbox":
        return (yield from stage("process_mail"))
    for name in ("retrieve_jd", "research_policy", "retrieve_evidence", "analyze_fit"):
        yield from stage(name)
    while True:
        strategy = yield from stage("strategy")
        if strategy["status"] == "SKIP":
            return strategy
        yield from stage("tailor_resume")
        yield from stage("outreach")
        if strategy["status"] not in {"HOLD", "NEEDS_REVIEW"}:
            break
        resumed = yield from applied_event("resume")
        if resumed["status"] == "REASSESS":
            raise _Reassess()
    if strategy["status"] == "REFERRAL_FIRST":
        yield from applied_event("referral_sent")
        referral = yield {"type": "race", "name": "referral_response", "timer": "referral",
                          "transition": "referral_wait", "phase": "AWAITING_REFERRAL"}
        if referral["event_ref"] is not None:
            yield _activity("event", "referral_response", event_ref=referral["event_ref"])
        else:
            yield _activity("transition", "referral_timeout")
    while True:
        yield _activity("transition", "approval_check")
        decision = yield from applied_event("approval")
        if decision["status"] == "CLOSED":
            return decision
        if decision["status"] != "APPROVED":
            continue
        yield _activity("transition", "manual_applied_check")
        event = yield {"type": "event", "name": "manual_applied", "phase": "AWAITING_MANUAL_APPLIED"}
        applied = yield _activity("event", "manual_applied", event_ref=event["event_ref"])
        if applied["status"] == "REASSESS":
            raise _Reassess()
        if applied["ok"] and applied["status"] == "APPLIED":
            break
    response = yield {"type": "race", "name": "response", "timer": "followup",
                      "transition": "followup_wait", "phase": "AWAITING_RESPONSE"}
    if response.get("response_received"):
        return (yield _activity("transition", "response_check"))
    if response["event_ref"] is not None:
        return (yield _activity("event", "response", event_ref=response["event_ref"]))
    return (yield _activity("transition", "followup_due"))


class V2WorkflowEngine:
    """Attach before ``host_engine.start_worker()``; never create a second worker."""
    allowed_events = EVENTS

    def __init__(self, service, *, host_engine=None, mode=None, data_dir=None,
                 referral_seconds=172800, followup_seconds=604800, demo=False):
        self.service = service
        self.host = host_engine
        self.mode = mode or (host_engine.mode if host_engine else "local")
        if self.mode not in {"local", "diagrid"}:
            raise ValueError("Workflow mode must be local or diagrid")
        if host_engine and self.mode != host_engine.mode:
            raise ValueError("V1 and V2 must share the worker mode")
        if min(referral_seconds, followup_seconds) <= 0:
            raise ValueError("Waiting periods must be positive")
        if not demo and (referral_seconds < 172800 or followup_seconds < 60):
            raise ValueError("Accelerated timers require explicit demo=True")
        self.seconds = {"referral": float(referral_seconds), "followup": float(followup_seconds)}
        self.demo = bool(demo)
        self.client = None
        self.runtime = None
        self._workflows = {}
        self._lock = threading.RLock()
        root = Path(data_dir or service.data_dir)
        root.mkdir(parents=True, exist_ok=True)
        self.path = root / "v2-workflows.sqlite3"
        with self._db() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS runs(run_id TEXT PRIMARY KEY, workflow_id TEXT UNIQUE NOT NULL,
                  kind TEXT NOT NULL, mode TEXT NOT NULL, phase TEXT NOT NULL, deadline TEXT,
                  cursor INTEGER NOT NULL DEFAULT 0, last_result TEXT, error_code TEXT);
                CREATE TABLE IF NOT EXISTS journal(run_id TEXT, position INTEGER, command TEXT, result TEXT,
                  PRIMARY KEY(run_id,position));
                CREATE TABLE IF NOT EXISTS events(seq INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT,
                  name TEXT, event_ref TEXT, delivered INTEGER DEFAULT 0, consumed INTEGER DEFAULT 0,
                  UNIQUE(run_id,name,event_ref));
                CREATE TABLE IF NOT EXISTS attempts(seq INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT,
                  operation TEXT, stage TEXT, pid INTEGER, started_at TEXT, duration_ms REAL,
                  status TEXT, error_code TEXT, result_ref TEXT, artifact_reused INTEGER DEFAULT 0);
                CREATE TABLE IF NOT EXISTS faults(run_id TEXT PRIMARY KEY, stage TEXT, fired INTEGER DEFAULT 0);
            """)
            if "wait_seconds" not in {row[1] for row in db.execute("PRAGMA table_info(runs)")}:
                db.execute("ALTER TABLE runs ADD COLUMN wait_seconds TEXT")
        if host_engine:
            if host_engine.started:
                raise ValueError("Attach V2 before starting the existing worker")
            prior = host_engine.registration_callback
            def register(runtime, client):
                if prior:
                    prior(runtime, client)
                self.register(runtime, client)
            host_engine.registration_callback = register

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

    def _run(self, run_id):
        with self._db() as db:
            row = db.execute("SELECT * FROM runs WHERE run_id=?", (run_id,)).fetchone()
        if row is None:
            raise ValueError("Unknown V2 workflow run")
        return dict(row)

    def _phase(self, run_id, phase, deadline=None, result=None):
        with self._db() as db:
            db.execute("UPDATE runs SET phase=?,deadline=CASE WHEN ?='COMPLETE' THEN NULL ELSE COALESCE(?,deadline) END,last_result=COALESCE(?,last_result),error_code=? WHERE run_id=?",
                       (phase, phase, deadline, json.dumps(result) if result else None,
                        result.get("error_code") if result else None, run_id))

    def start_worker(self):
        if self.mode == "diagrid":
            if not self.client or not self.host or not self.host.started:
                raise RuntimeError("Start the shared V1/V2 worker first")
            self._flush_events()
        self.flush_pending_mail_events()

    def stop_worker(self):
        """The owning host shuts down the shared runtime, never this adapter."""

    def start(self, run, kind=None, *, checkpoint_stage=None):
        run_id = _identifier(run["id"] if "id" in run else run["run_id"])
        workflow_id = _identifier(run["workflow_id"])
        kind = kind or run.get("kind", "opportunity")
        if kind not in WORKFLOW_NAMES:
            raise ValueError("Unsupported V2 workflow kind")
        with self._lock:
            with self._db() as db:
                previous = db.execute("SELECT * FROM runs WHERE run_id=?", (run_id,)).fetchone()
                if previous and (previous["workflow_id"] != workflow_id or previous["mode"] != self.mode or previous["kind"] != kind):
                    raise ValueError("Existing run identity and mode cannot change during recovery")
                db.execute("INSERT OR IGNORE INTO runs(run_id,workflow_id,kind,mode,phase,wait_seconds) VALUES(?,?,?,?,?,?)",
                           (run_id, workflow_id, kind, self.mode, "CREATED", json.dumps(self._wait_seconds(run))))
            if checkpoint_stage is not None:
                if previous and previous["phase"] != "CREATED":
                    raise ValueError("A startup checkpoint must be armed before scheduling")
                self.arm_checkpoint(run_id, checkpoint_stage)
            if self.mode == "diagrid":
                if not self.client or not self.host or not self.host.started:
                    raise RuntimeError("Shared Diagrid worker is not running")
                if previous and previous["phase"] != "CREATED":
                    return workflow_id
                if self.client.get_workflow_state(workflow_id) is None:
                    wait_seconds = self._wait_seconds(run)
                    self.client.schedule_new_workflow(self._workflows[kind], instance_id=workflow_id,
                        input={"run_id": run_id, "referral_seconds": wait_seconds["referral"],
                               "followup_seconds": wait_seconds["followup"]})
                self._phase(run_id, "SCHEDULED")
            else:
                self.tick()
        return workflow_id

    def _wait_seconds(self, run):
        values = run.get("wait_seconds")
        if values is None:
            return self.seconds
        if (not isinstance(values, dict) or set(values) != {"referral", "followup"}
                or any(type(v) not in {int, float} for v in values.values())
                or values["referral"] < 172800 or values["followup"] < 3600):
            raise ValueError("Private workflow waiting periods must use normal durable timers")
        return values

    def event(self, run_id, name, payload=None):
        _identifier(run_id)
        if name not in EVENTS:
            raise ValueError("Unsupported V2 event")
        self._run(run_id)
        # This local intake validates/persists private data. A response commits
        # follow-up cancellation before acknowledgment, closing the timer race.
        value = self.service.persist_event(run_id, name, dict(payload or {}))
        event_ref = _identifier(value["event_ref"])
        with self._db() as db:
            db.execute("INSERT OR IGNORE INTO events(run_id,name,event_ref) VALUES(?,?,?)",
                       (run_id, name, event_ref))
        if self.mode == "diagrid":
            self._flush_events(run_id)
        else:
            self.tick()
        return {"accepted": True, "run_id": run_id, "event_ref": event_ref}

    def _flush_events(self, run_id=None):
        if not self.client:
            return
        with self._lock:
            with self._db() as db:
                rows = db.execute("SELECT e.*,r.workflow_id FROM events e JOIN runs r USING(run_id) "
                    "WHERE delivered=0" + (" AND e.run_id=?" if run_id else "") + " ORDER BY seq",
                    (run_id,) if run_id else ()).fetchall()
            for row in rows:
                self.client.raise_workflow_event(row["workflow_id"], row["name"], data={"event_ref": row["event_ref"]})
                with self._db() as db:
                    db.execute("UPDATE events SET delivered=1 WHERE seq=?", (row["seq"],))

    def flush_pending_mail_events(self):
        """Transfer the domain's committed mailbox outbox using opaque refs."""
        pending = getattr(self.service,"pending_mail_events",None)
        if pending is None:
            return
        for item in pending():
            run_id = _identifier(item["run_id"])
            event_ref = _identifier(item["event_ref"])
            name = item["event_name"]
            if name not in {"response","referral_response"}:
                raise ValueError("Unsupported mailbox event name")
            try:
                self._run(run_id)
            except ValueError:
                # A workflow may not have been scheduled yet; keep its outbox.
                continue
            with self._db() as db:
                db.execute("INSERT OR IGNORE INTO events(run_id,name,event_ref) VALUES(?,?,?)",(run_id,name,event_ref))
            # The engine outbox has committed before clearing the domain outbox.
            self.service.acknowledge_mail_event(event_ref)
        if self.mode == "diagrid":
            self._flush_events()

    def arm_checkpoint(self, run_id, stage):
        if not self.demo or os.environ.get("CAREERFLOW_ALLOW_CRASH") != "1":
            raise ValueError("Checkpoint exits require explicit demo and crash configuration")
        if stage not in STAGES:
            raise ValueError("Only completed stage results may trigger a checkpoint exit")
        self._run(run_id)
        with self._db() as db:
            db.execute("INSERT INTO faults(run_id,stage) VALUES(?,?) ON CONFLICT(run_id) DO UPDATE SET stage=excluded.stage,fired=0", (run_id, stage))

    def _execute(self, run_id, command):
        operation, name = command["operation"], command["name"]
        if operation == "stage" and name not in STAGES or operation == "event" and name not in EVENTS or operation == "transition" and name not in TRANSITIONS:
            raise ValueError("Unknown V2 activity")
        started = time.perf_counter()
        with self._db() as db:
            attempt = db.execute("INSERT INTO attempts(run_id,operation,stage,pid,started_at,status) VALUES(?,?,?,?,?,?)",
                (run_id, operation, name, os.getpid(), iso(utcnow()), "STARTED")).lastrowid
        try:
            if operation == "stage":
                value = self.service.run_activity(run_id, name)
            elif operation == "event":
                value = self.service.apply_event(run_id, name, _identifier(command["event_ref"]))
            elif operation == "transition":
                value = self.service.transition(run_id, name, command.get("deadline"))
            else:
                raise ValueError("Unknown V2 operation")
            result = safe_envelope(value, run_id)
        except Exception:
            # Do not serialize arbitrary provider/validation exception text.
            result = {"ok": False, "run_id": run_id, "status": "BLOCKED", "result_ref": None, "error_code": "ACTIVITY_ERROR"}
        with self._db() as db:
            reused = bool(result["result_ref"] and db.execute("SELECT 1 FROM attempts WHERE run_id=? AND operation=? AND stage=? AND result_ref=? AND seq<>? LIMIT 1",
                (run_id, operation, name, result["result_ref"], attempt)).fetchone())
            db.execute("UPDATE attempts SET duration_ms=?,status=?,error_code=?,result_ref=?,artifact_reused=? WHERE seq=?",
                (round((time.perf_counter()-started)*1000, 2), result["status"], result["error_code"], result["result_ref"], int(reused), attempt))
            fault = db.execute("SELECT * FROM faults WHERE run_id=? AND stage=? AND fired=0", (run_id,name)).fetchone()
            crash = bool(fault and operation == "stage" and result["ok"] and self.demo and os.environ.get("CAREERFLOW_ALLOW_CRASH") == "1")
            if crash:
                db.execute("UPDATE faults SET fired=1 WHERE run_id=?", (run_id,))
        if crash:
            # Both domain result/cache and the once-only marker are committed.
            # Dapr may replay this activity; run_activity must return its cache.
            os._exit(87)
        if operation == "stage" and name == "process_mail" and result["ok"]:
            self.flush_pending_mail_events()
        return result

    def register(self, runtime, client):
        from dapr.ext.workflow import when_any
        self.runtime, self.client = runtime, client
        for operation, names in (("stage", STAGES), ("event", sorted(EVENTS)), ("transition", sorted(TRANSITIONS))):
            for name in names:
                def make_activity(op, stage):
                    def activity(ctx, item):
                        command = {"operation": op, "name": stage}
                        for key in ("event_ref", "deadline"):
                            if key in item:
                                command[key] = item[key]
                        return self._execute(item["run_id"], command)
                    return activity
                runtime.register_activity(make_activity(operation,name), name=f"careerflow.v2.{operation}.{name}")
        for kind, workflow_name in WORKFLOW_NAMES.items():
            def make_workflow(run_kind):
                def orchestrate(ctx, item):
                    run_id = item["run_id"]
                    generator = plan(run_kind)
                    result = None
                    while True:
                        try:
                            command = generator.send(result)
                        except StopIteration as done:
                            ctx.set_custom_status(json.dumps({"run_id": run_id, "phase": "COMPLETE"}))
                            return done.value
                        phase = command.get("phase") or command["name"].upper()
                        ctx.set_custom_status(json.dumps({"run_id": run_id, "phase": phase}))
                        if command["type"] == "activity":
                            fields = {key: command[key] for key in ("event_ref", "deadline") if key in command}
                            # No automatic provider retries. Crash recovery replays
                            # against the persisted result and guarded budget cache.
                            result = yield ctx.call_activity(f"careerflow.v2.{command['operation']}.{command['name']}", input={"run_id":run_id, **fields})
                        elif command["type"] == "event":
                            result = yield ctx.wait_for_external_event(command["name"])
                        else:
                            deadline = ctx.current_utc_datetime + timedelta(seconds=item[command["timer"]+"_seconds"])
                            waiting = yield ctx.call_activity(f"careerflow.v2.transition.{command['transition']}", input={"run_id": run_id,"deadline":iso(deadline)})
                            if command["timer"] == "followup" and waiting["status"] == "RESPONSE_RECEIVED":
                                result = {"event_ref": None,"response_received":True}
                                continue
                            response = ctx.wait_for_external_event(command["name"])
                            timer = ctx.create_timer(deadline)
                            winner = yield when_any([response,timer])
                            result = response.get_result() if winner == response else {"event_ref": None}
                return orchestrate
            workflow = make_workflow(kind)
            self._workflows[kind] = workflow
            runtime.register_workflow(workflow, name=workflow_name)

    def status(self, run_id):
        run = self._run(run_id)
        output = {"run_id":run_id,"workflow_id":run["workflow_id"],"kind":run["kind"],
                  "mode":"LIVE" if self.mode == "diagrid" else "LOCAL", "phase":run["phase"],
                  "deadline":run["deadline"],"error_code":run["error_code"]}
        with self._db() as db:
            output["attempts"] = [dict(row) for row in db.execute("SELECT operation,stage,pid,started_at,duration_ms,status,error_code,result_ref,artifact_reused FROM attempts WHERE run_id=? ORDER BY seq", (run_id,))]
        if self.client:
            state = self.client.get_workflow_state(run["workflow_id"])
            output["runtime_status"] = state.runtime_status.name if state else "NOT_FOUND"
            if state and state.serialized_custom_status:
                try:
                    custom = json.loads(state.serialized_custom_status)
                    output["phase"] = custom.get("phase", output["phase"])
                except (ValueError, AttributeError):
                    pass
        return output

    def tick(self, now: datetime | None = None):
        """Replay LOCAL command results and advance until an external wait."""
        if self.mode != "local":
            return []
        self.flush_pending_mail_events()
        now = now or datetime.now(timezone.utc)
        changed = []
        with self._lock:
            with self._db() as db:
                runs = [dict(row) for row in db.execute("SELECT * FROM runs WHERE phase<>'COMPLETE'")]
            for run in runs:
                run_id = run["run_id"]
                generator, result, position = plan(run["kind"]), None, 0
                for _ in range(500):
                    try:
                        command = generator.send(result)
                    except StopIteration as done:
                        self._phase(run_id,"COMPLETE", result=done.value)
                        break
                    encoded = json.dumps(command,sort_keys=True)
                    with self._db() as db:
                        prior = db.execute("SELECT * FROM journal WHERE run_id=? AND position=?", (run_id,position)).fetchone()
                    if prior:
                        if prior["command"] != encoded:
                            raise RuntimeError("LOCAL V2 replay command changed; preserve workflow version")
                        result = json.loads(prior["result"])
                        position += 1
                        continue
                    self._phase(run_id, command.get("phase") or command["name"].upper())
                    if command["type"] == "activity":
                        result = self._execute(run_id,command)
                    else:
                        with self._db() as db:
                            event = db.execute("SELECT * FROM events WHERE run_id=? AND name=? AND consumed=0 ORDER BY seq LIMIT 1",(run_id,command["name"])).fetchone()
                        if command["type"] == "race":
                            with self._db() as db:
                                pending = db.execute("SELECT deadline,cursor FROM runs WHERE run_id=?", (run_id,)).fetchone()
                            deadline = pending["deadline"] if pending["cursor"] == position else None
                            if not deadline:
                                seconds = json.loads(run["wait_seconds"]) if run.get("wait_seconds") else self.seconds
                                deadline = iso(now + timedelta(seconds=seconds[command["timer"]]))
                                waiting = self._execute(run_id,_activity("transition",command["transition"],deadline=deadline))
                                if command["timer"] == "followup" and waiting["status"] == "RESPONSE_RECEIVED":
                                    result = {"event_ref": None,"response_received":True}
                                    with self._db() as db:
                                        db.execute("INSERT INTO journal VALUES(?,?,?,?)",(run_id,position,encoded,json.dumps(result)))
                                    position += 1
                                    continue
                                with self._db() as db:
                                    db.execute("UPDATE runs SET deadline=?,cursor=? WHERE run_id=?", (deadline,position,run_id))
                            if event is None and now < parsed(deadline):
                                break
                        elif event is None:
                            break
                        result = {"event_ref":event["event_ref"] if event else None}
                        with self._db() as db:
                            if event:
                                db.execute("UPDATE events SET consumed=1 WHERE seq=?", (event["seq"],))
                            db.execute("INSERT INTO journal VALUES(?,?,?,?)",(run_id,position,encoded,json.dumps(result)))
                        position += 1
                        continue
                    with self._db() as db:
                        db.execute("INSERT INTO journal VALUES(?,?,?,?)",(run_id,position,encoded,json.dumps(result)))
                    position += 1
                changed.append(self.status(run_id))
        return changed
