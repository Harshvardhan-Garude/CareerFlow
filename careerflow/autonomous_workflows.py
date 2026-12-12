"""Versioned autonomous acquisition; existing orchestration is not changed."""
import json
from .v3_workflows import V3WorkflowEngine
from .autonomous_discovery import STAGES


def autonomous_plan():
    plan = yield {"stage":"plan","unit_id":None}
    for identity in plan["unit_ids"]:
        yield {"stage":"source","unit_id":identity}
    ranked = yield {"stage":"rank","unit_id":None}
    for identity in ranked["unit_ids"]:
        yield {"stage":"verify","unit_id":identity}
    return (yield {"stage":"finalize","unit_id":None})


class AutonomousWorkflowEngine(V3WorkflowEngine):
    def register(self, runtime, client):
        self.client = client
        for stage in STAGES:
            def make_activity(name):
                def activity(ctx,item):
                    return self.service.run_activity(item["batch_id"],name,item.get("unit_id"))
                return activity
            runtime.register_activity(make_activity(stage),name="careerflow.v4.discovery."+stage)
        def orchestrate(ctx,item):
            generator,result = autonomous_plan(),None
            while True:
                try:
                    command=generator.send(result)
                except StopIteration as done:
                    ctx.set_custom_status(json.dumps({"batch_id":item["batch_id"],"phase":done.value["status"]}))
                    return done.value
                ctx.set_custom_status(json.dumps({"batch_id":item["batch_id"],"phase":command["stage"].upper()}))
                result=yield ctx.call_activity("careerflow.v4.discovery."+command["stage"],input={"batch_id":item["batch_id"],"unit_id":command["unit_id"]})
        self.workflow=orchestrate
        runtime.register_workflow(orchestrate,name="careerflow.discovery.v4")

    def tick(self):
        if self.mode != "local":
            return []
        completed=[]
        with self._lock:
            for batch in self.service.batches():
                if batch["status"] != "RUNNING":
                    continue
                plan,result=autonomous_plan(),None
                while True:
                    try:
                        command=plan.send(result)
                    except StopIteration:
                        break
                    result=self.service.run_activity(batch["id"],command["stage"],command["unit_id"])
                completed.append(batch["id"])
        return completed
