"""Bounded, real Diagrid V2 recovery proof using synthetic candidate evidence.

Run only when the existing durable-agent identity has no other live worker.
This harness owns its child worker, keeps one data directory across restarts,
and uses the existing repository-wide guarded model ledger. It never submits
an ATS application or sends mail. Real public jobs and synthetic lifecycle
events are reported separately. Provider failures fail the proof explicitly.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sqlite3
import sys
import time

from live_demo import Demo, ROOT, now


def budget_snapshot():
    """Read the existing shared ledger without creating or replacing it."""
    path = ROOT / ".local" / "private" / "llm-budget.sqlite3"
    if not path.is_file():
        raise RuntimeError("The existing global model ledger is required")
    db = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True)
    db.row_factory = sqlite3.Row
    try:
        rows = [dict(row) for row in db.execute("SELECT id,operation,state,accounted,reserved,input_tokens,output_tokens FROM requests ORDER BY created_at")]
        return {"attempt_count":len(rows), "accounted_spend_usd":sum(row["accounted"] for row in rows)/1_000_000,
                "unresolved_count":sum(row["state"] in {"RESERVED","UNKNOWN"} for row in rows),
                "requests":[{**{k:v for k,v in row.items() if k not in {"accounted","reserved"}},
                             "cost_usd":row["accounted"]/1_000_000} for row in rows]}
    finally:
        db.close()


def safe_detail(detail):
    """Select only evidence metadata; no JD, profile, draft, or email content."""
    run, artifacts = detail["run"], detail.get("artifacts",{})
    model = {}
    for name, artifact in artifacts.items():
        value = artifact.get("data",{})
        if isinstance(value,dict) and value.get("provider"):
            model[name] = {key:value.get(key) for key in ("provider","model","mode","request_id","cache_hit","cost_usd","usage")}
    workflow = detail.get("workflow",{})
    timeline = [{"event":entry["event"],"at":entry.get("at"),"details":{
        key:entry.get("details",{}).get(key) for key in ("stage","result_ref","cache_hit","error_code","event_id")
        if key in entry.get("details",{})}} for entry in detail.get("timeline",[])]
    return {"run_id":run["id"],"workflow_id":run["workflow_id"],"status":run["status"],
            "strategy":run.get("strategy"),"followup_status":run.get("followup_status"),
            "referral_status":run.get("referral_status"),"completed_stages":list(run.get("stages",{})),
            "stage_refs":{name:record.get("result_ref") for name,record in run.get("stages",{}).items()},
            "model":model,"workflow":workflow,"timeline":timeline}


def recovery_attempt_proof(attempts, stage):
    """Separate crash replay from later explicit, cached reassessment attempts."""
    successful=[a for a in attempts if a["operation"]=="stage" and a["stage"]==stage and a.get("result_ref")]
    if not successful:
        raise AssertionError("No committed checkpoint-stage result exists")
    original=successful[0]
    replay=next((a for a in successful[1:] if a["pid"]!=original["pid"] and a.get("artifact_reused")==1
                 and a["result_ref"]==original["result_ref"]),None)
    if replay is None:
        raise AssertionError("No different-PID replay reused the committed checkpoint result")
    if any(a["result_ref"]!=original["result_ref"] or not a.get("artifact_reused") for a in successful[1:]):
        raise AssertionError("A checkpoint result changed or was recomputed during the recovery proof")
    retrievals=[a for a in attempts if a["operation"]=="stage" and a["stage"]=="retrieve_jd" and a.get("result_ref")]
    if not retrievals or any(a["result_ref"]!=retrievals[0]["result_ref"] or not a.get("artifact_reused") for a in retrievals[1:]):
        raise AssertionError("Completed JD retrieval was not preserved across recovery/reassessment")
    return {"before_pid":original["pid"],"after_pid":replay["pid"],"checkpoint_result_ref":original["result_ref"],
            "checkpoint_activity_attempts":len(successful),"checkpoint_artifact_reuses":sum(bool(a.get("artifact_reused")) for a in successful),
            "jd_activity_attempts":len(retrievals),"jd_artifact_reuses":sum(bool(a.get("artifact_reused")) for a in retrievals),
            "worker_pids":list(dict.fromkeys(a["pid"] for a in attempts))}


class V2Demo(Demo):
    def __init__(self,args):
        if args.resume and not args.data_dir:
            raise RuntimeError("Resume requires the original --data-dir and --output")
        super().__init__(args)
        self.env.update(CAREERFLOW_V2_DATA_DIR=str(self.directory / "v2-private"),
                        CAREERFLOW_LLM_PROVIDER="openai", CAREERFLOW_LLM_MAX_OUTPUT_TOKENS=str(args.max_output_tokens))
        self.report = {"started_at":now(),"provider":"LIVE_DIAGRID","candidate":"SYNTHETIC",
                       "public_research":"LIVE","application_and_mail_effects":"SYNTHETIC_MANUAL_EVENTS",
                       "network_message_sends":0,"ats_submissions":0,"requests":[],"workers":[],
                       "scenarios":{},"completed":False}
        if args.resume:
            if not self.output.is_file():
                raise RuntimeError("Resume requires the existing evidence output file")
            self.report=json.loads(self.output.read_text(encoding="utf-8"))
            if self.report.get("provider")!="LIVE_DIAGRID" or self.report.get("candidate")!="SYNTHETIC":
                raise RuntimeError("The evidence file is not a V2 synthetic verification")
            self.generation=max((worker["generation"] for worker in self.report.get("workers",[])),default=0)
            if self.report.get("failure"):
                self.report.setdefault("prior_failures",[]).append(self.report.pop("failure"))
            self.report.setdefault("resumed_at",[]).append(now())

    def detail(self,run_id):
        return self.request("GET",f"/api/v2/runs/{run_id}")

    def checkpoint_state(self,run_id):
        path=self.directory/"v2-private"/"v2-workflows.sqlite3"
        if not path.exists():
            return None
        with sqlite3.connect(f"file:{path.as_posix()}?mode=ro",uri=True) as db:
            db.row_factory=sqlite3.Row
            marker=db.execute("SELECT stage,fired FROM faults WHERE run_id=?",(run_id,)).fetchone()
            if marker is None:
                return None
            attempts=[dict(row) for row in db.execute("SELECT operation,stage,pid,status,result_ref,artifact_reused,started_at FROM attempts WHERE run_id=? ORDER BY seq",(run_id,))]
        return {**dict(marker),"attempts":attempts}

    @staticmethod
    def run_from_response(response):
        value = response["run"]
        return value["run"] if "run" in value else value

    def start_run(self,job_id,checkpoint=None):
        existing=next((run for run in self.request("GET","/api/v2/state").get("runs",[])
                       if run.get("job_id")==job_id and run.get("profile_id")=="synthetic"),None)
        if existing:
            if checkpoint:
                # An armed/recovered run keeps its original once-only marker;
                # rearming would corrupt the claimed crash/recovery experiment.
                marker=self.checkpoint_state(existing["id"])
                if marker and marker["stage"]!=checkpoint:
                    raise RuntimeError("An existing run belongs to a different checkpoint experiment")
                if marker is None:
                    detail=self.detail(existing["id"])
                    attempts=detail.get("workflow",{}).get("attempts",[])
                    if any(a["stage"]==checkpoint for a in attempts):
                        raise RuntimeError("Cannot retrofit a checkpoint after its stage already ran")
                    self.request("POST",f"/api/v2/runs/{existing['id']}/arm-checkpoint",{"stage":checkpoint})
            if existing.get("status")=="BLOCKED":
                self.event_v2(existing,"resume",{"id":"explicit-demo-resume-"+str(self.generation)})
                self.wait_detail(existing["id"],lambda d:d["run"].get("status")!="BLOCKED",
                                 "explicit blocked-run resume",allow_blocked=True)
            return existing
        payload = {"job_id":job_id,"profile_id":"synthetic"}
        if checkpoint:
            payload["demo_checkpoint_stage"] = checkpoint
        return self.run_from_response(self.request("POST","/api/v2/runs",payload))

    def event_v2(self,run,name,payload):
        return self.request("POST",f"/api/v2/runs/{run['id']}/events",{"name":name,"payload":payload})

    def wait_detail(self,run_id,predicate,description,timeout=180,allow_blocked=False):
        deadline = time.monotonic()+timeout
        last = None
        while time.monotonic()<deadline:
            last = self.detail(run_id)
            if predicate(last):
                return last
            if last["run"].get("status") == "BLOCKED" and not allow_blocked:
                raise RuntimeError("V2 proof blocked: "+str(last["run"].get("error_code","UNKNOWN")))
            time.sleep(.5)
        raise TimeoutError("Timed out waiting for "+description+"; phase="+str((last or {}).get("workflow",{}).get("phase")))

    def wait_materials(self,run):
        return self.wait_detail(run["id"],lambda detail: "outreach" in detail["run"].get("stages",{}),"completed V2 materials")

    def wait_checkpoint_exit(self,run):
        deadline=time.monotonic()+180
        while time.monotonic()<deadline:
            if not self.health():
                # A recorded once-only fault proves intentional post-commit exit;
                # a random health failure is not accepted as recovery evidence.
                dbpath=self.directory/"v2-private"/"v2-workflows.sqlite3"
                if not dbpath.exists():
                    raise RuntimeError("V2 worker exited without a checkpoint database")
                with sqlite3.connect(f"file:{dbpath.as_posix()}?mode=ro",uri=True) as db:
                    marker=db.execute("SELECT stage,fired FROM faults WHERE run_id=?",(run["id"],)).fetchone()
                if marker and marker[1] == 1:
                    self.report["workers"][-1].update(stopped_at=now(),stop_reason="committed_v2_checkpoint",stage=marker[0])
                    time.sleep(.5)
                    return marker[0]
                raise RuntimeError("Worker vanished without a committed checkpoint marker")
            time.sleep(.3)
        raise TimeoutError("Worker did not perform its own post-commit checkpoint exit")

    def live_jobs(self):
        if self.args.live_job_ids:
            return self.args.live_job_ids
        if self.report.get("discovery",{}).get("jobs"):
            return [job["id"] for job in self.report["discovery"]["jobs"][:3]]
        response=self.request("POST","/api/v2/discovery",{"source":"company","company_id":self.args.company,"limit":3})
        batch=self.run_from_response(response)
        detail=self.wait_detail(batch["id"],lambda d:d.get("workflow",{}).get("runtime_status")=="COMPLETED","public job discovery")
        jobs=detail.get("artifacts",{}).get("discovery_search",{}).get("data",{}).get("jobs",[])
        jobs=[job for job in jobs if job.get("mode")=="LIVE" and job.get("description")]
        if len(jobs)<3:
            raise RuntimeError("Three discovered live public opportunities are needed for the bounded proof")
        self.report["discovery"]={"workflow_id":batch["workflow_id"],"job_count":len(jobs),
                                  "jobs":[{"id":j["id"],"verification_status":j.get("verification_status"),
                                           "description_chars":len(j.get("description",""))} for j in jobs]}
        self.save()
        return [job["id"] for job in jobs[:3]]

    def recovery(self,job_id,stage,name):
        if self.report["scenarios"].get(name,{}).get("result")=="passed":
            return
        before_pid=self.worker_pid
        before_budget=budget_snapshot()
        run=self.start_run(job_id,stage)
        pending=self.report.setdefault("pending_scenarios",{}).get(name)
        if pending:
            before_pid=pending["before_pid"]
            before_budget=pending["before_budget"]
        else:
            self.report["pending_scenarios"][name]={"run_id":run["id"],"workflow_id":run["workflow_id"],
                "before_pid":before_pid,"before_budget":before_budget}
            self.save()
        marker=self.checkpoint_state(run["id"])
        already_restarted=bool(marker and marker["fired"] and self.health())
        if already_restarted and pending is None:
            before_budget=None
            self.report["pending_scenarios"][name]["before_budget"]=None
        fired=stage if already_restarted else self.wait_checkpoint_exit(run)
        committed_budget=(pending or {}).get("committed_budget") or (None if already_restarted else budget_snapshot())
        if committed_budget is None:
            if stage=="analyze_fit":
                raise RuntimeError("An AI proof needs its preserved pre-restart budget snapshot; no replacement snapshot may be claimed")
            # Research/PID proof can be reconstructed from persisted attempts;
            # never relabel a later budget snapshot as a checkpoint-time read.
            self.report["pending_scenarios"][name]["budget_snapshot_reconstruction"]="checkpoint_snapshot_unavailable"
        self.report["pending_scenarios"][name]["committed_budget"]=committed_budget
        self.save()
        if committed_budget and committed_budget["unresolved_count"]:
            raise RuntimeError("Unknown paid outcome detected; recovery proof must stop")
        if not already_restarted:
            self.boot()
        detail=self.wait_materials(run)
        evidence=safe_detail(detail)
        assert evidence["workflow_id"]==run["workflow_id"]
        attempts=[a for a in evidence["workflow"]["attempts"] if a["operation"]=="stage"]
        proof=recovery_attempt_proof(attempts,stage)
        before_pid=proof["before_pid"]
        self.report["pending_scenarios"][name]["before_pid"]=before_pid
        if stage=="analyze_fit":
            meta=evidence["model"].get("analyze_fit",{})
            assert meta.get("provider")=="openai" and meta.get("mode")=="LIVE"
            first_ids={x["id"] for x in before_budget["requests"]}
            real_fit=[x for x in committed_budget["requests"] if x["id"] not in first_ids and x["operation"]=="fit_v2" and x["state"]=="SETTLED"]
            assert len(real_fit)==1,"AI interruption must follow one actual committed guarded fit request"
            after=budget_snapshot()
            assert sum(x["id"]==real_fit[0]["id"] for x in after["requests"])==1
        self.report["scenarios"][name]={"result":"passed","checkpoint_stage":fired,
            "before_pid":before_pid,"after_pid":proof["after_pid"],"completion_pid":self.worker_pid,
            "recovery_attempt_proof":proof,"before_budget":before_budget,
            "committed_budget":committed_budget,"after_budget":budget_snapshot(),"evidence":evidence}
        self.save()
        return run

    def referral_and_mail(self):
        fixture=self.request("POST","/api/v2/demo/fixtures",{})
        job_id=fixture.get("referral_job_id") or fixture["job_id"]
        run=self.start_run(job_id)
        self.reassess_stale_referral_fixture(run)
        detail=self.wait_detail(run["id"],lambda d:d.get("workflow",{}).get("phase")=="AWAITING_REFERRAL_SENT","synthetic referral draft")
        self.event_v2(run,"referral_sent",{"id":"v2-demo-referral-sent","source":"SANDBOX","sent":True})
        self.wait_detail(run["id"],lambda d:d.get("workflow",{}).get("phase")=="AWAITING_REFERRAL","referral wait")
        before_pid=self.worker_pid
        self.stop_owned_worker("restart_during_v2_referral_wait")
        self.boot()
        self.event_v2(run,"referral_response",{"id":"v2-demo-referral-response","source":"SANDBOX","confirmed":True})
        detail=self.wait_detail(run["id"],lambda d:d.get("workflow",{}).get("phase")=="AWAITING_APPROVAL","referral response")
        self.event_v2(run,"approval",{"id":"v2-demo-approval","approved":True,"version":detail["run"]["version"]})
        self.wait_detail(run["id"],lambda d:d.get("workflow",{}).get("phase")=="AWAITING_MANUAL_APPLIED","manual confirmation wait")
        self.event_v2(run,"manual_applied",{"id":"v2-demo-manual-applied","source":"SANDBOX","confirmation":True,"version":detail["run"]["version"]})
        self.wait_detail(run["id"],lambda d:d.get("workflow",{}).get("phase")=="AWAITING_RESPONSE","followup timer")
        event={"id":"v2-demo-mail-"+run["id"],"event_id":"v2-demo-mail-"+run["id"],"run_id":run["id"],
               "type":"INTERVIEW","mode":"FIXTURE","source":"SYNTHETIC","at":now(),"message_id":"synthetic-v2-"+run["id"]}
        for _ in range(2):
            self.request("POST","/api/v2/mail/events",{"events":[event]})
        finished=self.wait_detail(run["id"],lambda d:d.get("workflow",{}).get("runtime_status")=="COMPLETED","duplicate-mail cancellation")
        safe=safe_detail(finished)
        assert finished["run"]["followup_status"]=="CANCELLED"
        matches=[entry for entry in finished.get("timeline",[]) if entry.get("details",{}).get("event_id")==event["event_id"] and entry["event"]=="mail_event"]
        assert len(matches)==1,"The normalized duplicate must produce exactly one application-history event"
        assert run["workflow_id"]==finished["run"]["workflow_id"]
        self.report["scenarios"]["referral_restart"]={"result":"passed","before_pid":before_pid,"after_pid":self.worker_pid,"evidence":safe}
        self.report["scenarios"]["duplicate_mail"]={"result":"passed","workflow_id":run["workflow_id"],"input_copies":2,"history_events":len(matches),"followup_status":"CANCELLED"}

    def reassess_stale_referral_fixture(self,run):
        """Wake an older approval wait after the explicit fixture policy change.

        The domain validates changed strategy inputs before checking the supplied
        version. The invalid version makes this a fail-closed wakeup: it cannot
        approve materials if reassessment is unexpectedly unnecessary.
        """
        detail=self.detail(run["id"])
        current=detail["run"]
        if (detail.get("workflow",{}).get("phase")=="AWAITING_APPROVAL"
                and current.get("strategy")!="REFERRAL_FIRST"
                and current.get("referral_status")!="RECEIVED"):
            self.event_v2(run,"approval",{"id":"fixture-policy-reassessment-"+str(self.generation),
                                          "version":-1,"approved":True})

    def run(self):
        current_budget=budget_snapshot()
        self.report.setdefault("budget_before",current_budget)
        if current_budget["unresolved_count"]:
            raise RuntimeError("Existing unresolved model outcomes block the live demonstration")
        try:
            self.boot()
            jobs=self.live_jobs()
            print("V2: completing baseline public research",flush=True)
            if not self.report.get("baseline"):
                baseline=self.start_run(jobs[0])
                self.report["baseline"]=safe_detail(self.wait_materials(baseline))
                self.report["milestone_a_completed_at"]=now()
                self.save()
            if self.args.baseline_only:
                self.report.update(budget_after=budget_snapshot(),milestone_a_complete=True)
                print("Milestone A materials completed; recovery scenarios remain pending",flush=True)
                return
            print("V2: recovering committed research",flush=True)
            self.recovery(jobs[1],"research_policy","interrupted_research")
            print("V2: recovering committed real guarded model output",flush=True)
            self.recovery(jobs[2],"analyze_fit","interrupted_ai")
            print("V2: referral restart and duplicate synthetic mailbox event",flush=True)
            self.referral_and_mail()
            self.report.update(completed=True,finished_at=now(),budget_after=budget_snapshot())
            before,after=self.report["budget_before"],self.report["budget_after"]
            self.report["incremental_cost_usd"]=round(after["accounted_spend_usd"]-before["accounted_spend_usd"],6)
            self.report["new_paid_requests"]=after["attempt_count"]-before["attempt_count"]
            print("V2 recovery proof completed; safe evidence: "+str(self.output),flush=True)
        except Exception as exc:
            self.report["failure"]={"type":type(exc).__name__,"at":now()}
            raise
        finally:
            if not self.args.keep_running:
                self.stop_owned_worker("v2_demo_finished")
            self.save()
            for handle in self.logs:
                handle.close()


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env-file",default=str(ROOT/".env"))
    parser.add_argument("--port",type=int,default=8011)
    parser.add_argument("--data-dir")
    parser.add_argument("--output")
    parser.add_argument("--company",default="ramp")
    parser.add_argument("--live-job-ids",nargs=3,metavar=("BASELINE","RESEARCH","AI"))
    parser.add_argument("--referral-seconds",type=int,default=90)
    parser.add_argument("--followup-seconds",type=int,default=90)
    parser.add_argument("--keep-running",action="store_true")
    parser.add_argument("--max-output-tokens",type=int,choices=range(128,1201),default=900)
    parser.add_argument("--resume",action="store_true",help="Continue the same data/evidence after an explicit correction")
    parser.add_argument("--baseline-only",action="store_true",help="Finish Milestone A, then leave recovery scenarios for --resume")
    V2Demo(parser.parse_args()).run()


if __name__=="__main__":
    main()
