"""Separate V3 discovery orchestration; V1/V2 history remains unchanged."""
from __future__ import annotations

import json
import threading

from .v3_discovery import STAGES


def discovery_plan():
    planned = yield {"stage": "plan", "unit_id": None}
    for company in planned["unit_ids"]:
        result = yield {"stage": "company", "unit_id": company}
        for job in result["unit_ids"]:
            yield {"stage": "job", "unit_id": job}
    return (yield {"stage": "finalize", "unit_id": None})


class V3WorkflowEngine:
    def __init__(self, service, host_engine=None, mode=None):
        self.service, self.host = service, host_engine
        self.mode = mode or (host_engine.mode if host_engine else "local")
        if self.mode not in {"local", "diagrid"}:
            raise ValueError("Select explicit local or diagrid workflow mode")
        if host_engine and (host_engine.started or self.mode != host_engine.mode):
            raise ValueError("Attach V3 to the same mode before the shared worker starts")
        self.client = None
        self.workflow = None
        self._lock = threading.RLock()
        if host_engine:
            prior = host_engine.registration_callback
            def register(runtime, client):
                if prior:
                    prior(runtime, client)
                self.register(runtime, client)
            host_engine.registration_callback = register

    def register(self, runtime, client):
        self.client = client
        for stage in STAGES:
            def make_activity(name):
                def activity(ctx, item):
                    return self.service.run_activity(item["batch_id"], name, item.get("unit_id"))
                return activity
            runtime.register_activity(make_activity(stage), name="careerflow.v3.discovery." + stage)

        def orchestrate(ctx, item):
            batch_id = item["batch_id"]
            generator, result = discovery_plan(), None
            while True:
                try:
                    command = generator.send(result)
                except StopIteration as done:
                    ctx.set_custom_status(json.dumps({"batch_id": batch_id, "phase": "COMPLETE"}))
                    return done.value
                ctx.set_custom_status(json.dumps({"batch_id": batch_id, "phase": command["stage"].upper()}))
                # No blind retries of potentially credit-consuming reads.
                result = yield ctx.call_activity("careerflow.v3.discovery." + command["stage"],
                                                  input={"batch_id": batch_id, "unit_id": command["unit_id"]})
        self.workflow = orchestrate
        runtime.register_workflow(orchestrate, name="careerflow.discovery.v3")

    def start(self, batch):
        with self._lock:
            current = self.service.batch(batch["id"])
            if current["status"] != "CREATED":
                return current["workflow_id"]
            if self.mode == "diagrid":
                if not self.client:
                    raise RuntimeError("V3 must attach to the existing running worker")
                if self.client.get_workflow_state(current["workflow_id"]) is None:
                    self.client.schedule_new_workflow(self.workflow, instance_id=current["workflow_id"], input={"batch_id": current["id"]})
            self.service.mark_scheduled(current["id"])
            if self.mode == "local":
                self.tick()
            return current["workflow_id"]

    def tick(self):
        if self.mode != "local":
            return []
        completed = []
        with self._lock:
            for batch in self.service.batches():
                if batch["status"] != "RUNNING":
                    continue
                generator, result = discovery_plan(), None
                while True:
                    try:
                        command = generator.send(result)
                    except StopIteration:
                        break
                    result = self.service.run_activity(batch["id"], command["stage"], command["unit_id"])
                completed.append(batch["id"])
        return completed

    def status(self, batch_id):
        batch = self.service.batch(batch_id)
        result = {"batch_id": batch_id, "workflow_id": batch["workflow_id"], "mode": "LIVE" if self.mode == "diagrid" else "LOCAL",
                  "runtime_status": batch["status"], "attempts": self.service.attempts(batch_id)}
        if self.client:
            state = self.client.get_workflow_state(batch["workflow_id"])
            result["runtime_status"] = state.runtime_status.name if state else "NOT_FOUND"
        return result


def mailbox_plan():
    fetched = yield {"stage": "fetch", "unit_id": None}
    for receipt in fetched["unit_ids"]:
        yield {"stage": "process", "unit_id": receipt}
    return (yield {"stage": "finalize", "unit_id": None})


class V3MailWorkflowEngine(V3WorkflowEngine):
    """Separate mailbox v3 registration; discovery's generator is unchanged."""

    def register(self, runtime, client):
        from .v3_mail import MAIL_STAGES
        self.client = client
        for stage in MAIL_STAGES:
            def make_activity(name):
                def activity(ctx, item):
                    return self.service.run_activity(item["batch_id"], name, item.get("unit_id"))
                return activity
            runtime.register_activity(make_activity(stage), name="careerflow.v3.mail." + stage)

        def orchestrate(ctx, item):
            generator, result = mailbox_plan(), None
            while True:
                try:
                    command = generator.send(result)
                except StopIteration as done:
                    ctx.set_custom_status(json.dumps({"batch_id": item["batch_id"], "phase": "COMPLETE"}))
                    return done.value
                ctx.set_custom_status(json.dumps({"batch_id": item["batch_id"], "phase": command["stage"].upper()}))
                result = yield ctx.call_activity("careerflow.v3.mail." + command["stage"],
                                                  input={"batch_id": item["batch_id"], "unit_id": command["unit_id"]})
        self.workflow = orchestrate
        runtime.register_workflow(orchestrate, name="careerflow.mailbox.v3")

    def tick(self):
        if self.mode != "local":
            return []
        completed = []
        with self._lock:
            for batch in self.service.batches():
                if batch["status"] != "RUNNING":
                    continue
                generator, result = mailbox_plan(), None
                while True:
                    try:
                        command = generator.send(result)
                    except StopIteration:
                        break
                    result = self.service.run_activity(batch["id"], command["stage"], command["unit_id"])
                completed.append(batch["id"])
        return completed
