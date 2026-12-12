"""Versioned referral workflow. All I/O and private payloads stay in activities."""
from __future__ import annotations
import json
import re
import threading
from .core import parse_date
from .referrals import STAGES, TERMINAL, identifier

WORKFLOW_NAME = "careerflow.referral.v1"
EVENT_NAME = "careerflow.referral.update"

def safe_envelope(result, run_id):
    allowed = {"run_id", "ok", "status", "result_ref", "error_code", "deadline", "deadline_kind", "terminal"}
    if not isinstance(result, dict) or set(result) != allowed or result["run_id"] != run_id or type(result["ok"]) is not bool or type(result["terminal"]) is not bool:
        raise ValueError("Invalid referral activity envelope")
    if not re.fullmatch(r"[A-Z_]{1,80}", result["status"]): raise ValueError("Invalid referral status")
    if result["error_code"] is not None and not re.fullmatch(r"[A-Z_]{1,80}", result["error_code"]): raise ValueError("Invalid referral error code")
    if result["result_ref"] is not None: identifier(result["result_ref"])
    if result["deadline"] is not None: parse_date(result["deadline"])
    if result["deadline_kind"] not in {None, "REFERRAL", "FOLLOWUP"}: raise ValueError("Invalid deadline kind")
    return dict(result)

def referral_plan():
    for stage in STAGES:
        while True:
            result = yield {"type": "activity", "stage": stage}
            if result["terminal"]: return result
            if result["ok"]: break
            while True:
                signal = yield {"type": "wait", "deadline": None}
                accepted = yield {"type": "event", "event_ref": signal["event_ref"]}
                if accepted["terminal"]: return accepted
                if accepted["ok"] and accepted["status"] == "PREPARING": break
    while True:
        state = yield {"type": "activity", "stage": "state"}
        if state["terminal"]: return state
        if state["status"] == "REASSESSING":
            yield {"type": "activity", "stage": "reassess"}
            continue
        signal = yield {"type": "wait", "deadline": state["deadline"]}
        if signal.get("event_ref"):
            yield {"type": "event", "event_ref": signal["event_ref"]}
        else:
            yield {"type": "timeout", "deadline": state["deadline"]}

class ReferralWorkflowEngine:
    def __init__(self, service, host_engine=None, mode=None):
        self.service, self.host = service, host_engine
        self.mode = mode or (host_engine.mode if host_engine else "local")
        if self.mode not in {"local", "diagrid"} or host_engine and (host_engine.started or host_engine.mode != self.mode): raise ValueError("Attach referrals before the shared worker starts")
        self.client = self.workflow = None
        self._lock = threading.RLock()
        if host_engine:
            prior = host_engine.registration_callback
            def register(runtime, client):
                if prior: prior(runtime, client)
                self.register(runtime, client)
            host_engine.registration_callback = register
    def _execute(self, run_id, kind, value=None):
        try:
            if kind == "event": result = self.service.apply_event(run_id, identifier(value))
            elif kind == "timeout": result = self.service.timeout(run_id, value)
            else: result = self.service.run_activity(run_id, kind)
            return safe_envelope(result, run_id)
        except Exception:
            # Never propagate database/provider exception text into cloud history.
            return {"run_id": identifier(run_id), "ok": False, "status": "BLOCKED", "result_ref": None,
                    "error_code": "ACTIVITY_REVIEW_REQUIRED", "deadline": None, "deadline_kind": None, "terminal": False}
    def register(self, runtime, client):
        from dapr.ext.workflow import when_any
        self.client = client
        for stage in (*STAGES, "state", "reassess", "event", "timeout"):
            def make_activity(name):
                def activity(ctx, item): return self._execute(item["run_id"], name, item.get("event_ref") if name == "event" else item.get("deadline"))
                return activity
            runtime.register_activity(make_activity(stage), name="careerflow.referral.v1."+stage)
        def orchestrate(ctx, item):
            run_id = identifier(item["run_id"])
            plan, result, pending_event = referral_plan(), None, None
            while True:
                try: command = plan.send(result)
                except StopIteration as done: return done.value
                if command["type"] == "wait":
                    ctx.set_custom_status(json.dumps({"run_id": run_id, "phase": "WAITING", "deadline": command["deadline"]}))
                    # Keep the same event waiter after a timer wins. An abandoned
                    # same-name waiter could consume the next human update.
                    if pending_event is None: pending_event = ctx.wait_for_external_event(EVENT_NAME)
                    event = pending_event
                    if command["deadline"]:
                        timer = ctx.create_timer(parse_date(command["deadline"]))
                        winner = yield when_any([event, timer])
                        result = event.get_result() if winner == event else {"event_ref": None}
                        if winner == event: pending_event = None
                    else:
                        result = yield event
                        pending_event = None
                else:
                    stage = command.get("stage", command["type"])
                    fields = {key: command[key] for key in ("event_ref", "deadline") if key in command}
                    ctx.set_custom_status(json.dumps({"run_id": run_id, "phase": stage.upper()}))
                    result = yield ctx.call_activity("careerflow.referral.v1."+stage, input={"run_id": run_id, **fields})
        self.workflow = orchestrate
        runtime.register_workflow(orchestrate, name=WORKFLOW_NAME)
    def start(self, run):
        with self._lock:
            current = self.service.run(run["id"])
            if self.mode == "diagrid":
                if not self.client: raise RuntimeError("Shared referral worker is not attached")
                if self.client.get_workflow_state(current["workflow_id"]) is None:
                    self.client.schedule_new_workflow(self.workflow, instance_id=current["workflow_id"], input={"run_id": current["id"]})
            self.service.mark_scheduled(current["id"])
            if self.mode == "local": self.tick()
            else: self.flush_events(current["id"])
            return current["workflow_id"]
    def start_worker(self):
        self.flush_events()

    def event(self, run_id, name, payload=None):
        ref = self.service.persist_event(run_id, name, payload)
        if self.service.run(run_id)["status"] in TERMINAL:
            # Completed orchestration stays complete. Later interview outcomes
            # are explicit local tracking updates with the same event journal.
            result = self.service.apply_event(run_id, ref)
            self.service.delivered(ref)
            if not result["ok"]:
                raise ValueError(result["error_code"] or "EVENT_REVIEW_REQUIRED")
            return {"event_ref": ref, "run": self.service.run(run_id), "local_tracking_update": True}
        if self.mode == "diagrid": self.flush_events(run_id)
        else: self.tick()
        return {"event_ref": ref, "run": self.service.run(run_id)}
    def flush_events(self, run_id=None):
        if self.mode != "diagrid" or not self.client: return
        for event in self.service.pending_events(run_id):
            run = self.service.run(event["run_id"])
            if not run["scheduled"]: continue
            if run["status"] in TERMINAL:
                # A completed workflow has no event waiter. Retain the local
                # tracked outcome or no-op result and drain the outbox without attempting
                # a cloud signal that could poison delivery for other runs.
                self.service.apply_event(run["id"], event["id"])
                self.service.delivered(event["id"])
                continue
            self.client.raise_workflow_event(run["workflow_id"], EVENT_NAME, data={"event_ref": event["id"]})
            self.service.delivered(event["id"])
    def tick(self):
        if self.mode != "local": return []
        completed = []
        with self._lock:
            for initial in self.service.runs():
                if not initial["scheduled"]: continue
                run_id = initial["id"]
                for event in self.service.pending_events(run_id):
                    self._execute(run_id, "event", event["id"]); self.service.delivered(event["id"])
                run = self.service.run(run_id)
                if run["status"] in TERMINAL: continue
                if run["status"] != "BLOCKED":
                    for stage in STAGES:
                        if stage not in run["stage_refs"]:
                            result = self._execute(run_id, stage)
                            if not result["ok"]: break
                    run = self.service.run(run_id)
                if run.get("deadline") and parse_date(run["deadline"]) <= self.service.clock(): self._execute(run_id, "timeout", run["deadline"])
                if self.service.run(run_id)["status"] == "REASSESSING": self._execute(run_id, "reassess")
                completed.append(run_id)
        return completed
    def status(self, run_id):
        detail = self.service.detail(run_id); run = detail["run"]
        result = {"workflow_id": run["workflow_id"], "mode": "LIVE" if self.mode == "diagrid" else "LOCAL", "runtime_status": run["status"], "deadline": run.get("deadline"), "attempts": detail["attempts"], "event_counts": detail["event_counts"]}
        if self.client:
            state = self.client.get_workflow_state(run["workflow_id"])
            result["runtime_status"] = state.runtime_status.name if state else "NOT_FOUND"
        return result
