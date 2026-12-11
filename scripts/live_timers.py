"""Bounded live Diagrid referral-expiry and follow-up-expiry verification.

Starts one owned worker, sends no referral or recruiter response, and verifies
real persisted timers advance the workflow. All jobs and effects are synthetic.
Do not run concurrently with another worker using the same Diagrid identity.
"""
import argparse
from pathlib import Path
from live_demo import Demo, ROOT, now


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--env-file", default=str(ROOT / ".env"))
    parser.add_argument("--port", type=int, default=8011)
    parser.add_argument("--data-dir")
    parser.add_argument("--output", default=str(ROOT / ".local" / "careerflow-timers.json"))
    parser.add_argument("--referral-seconds", type=int, default=20)
    parser.add_argument("--followup-seconds", type=int, default=20)
    parser.add_argument("--keep-running", action="store_true")
    args = parser.parse_args()
    demo = Demo(args)
    try:
        demo.boot()
        demo.request("POST", "/api/discover", {"provider": "fixture"})
        app = demo.start_app("relay-backend")
        app = demo.wait_app(app["id"], lambda a: a["state"] == "AWAITING_REFERRAL_SEND", "referral send confirmation")
        demo.event(app, "referral_sent", {"event_id": "timer-sent-" + app["id"], "source": "SANDBOX"})
        waiting = demo.wait_app(app["id"], lambda a: a["state"] == "AWAITING_REFERRAL" and a.get("referral_deadline"), "referral timer")
        print(f"Waiting for real {args.referral_seconds}s referral expiry", flush=True)
        expired = demo.wait_app(app["id"], lambda a: a["state"] == "AWAITING_APPROVAL" and a["referral_status"] == "TIMED_OUT", "referral timeout", timeout=args.referral_seconds + 45)
        demo.approve(expired)
        applied = demo.wait_app(app["id"], lambda a: a["state"] == "APPLIED", "post-timeout sandbox application")
        print(f"Waiting for real {args.followup_seconds}s follow-up expiry", flush=True)
        due = demo.wait_app(app["id"], lambda a: a["followup_status"] == "DUE", "follow-up due", timeout=args.followup_seconds + 45)
        timeline = demo.wait_complete(app["id"])
        assert due["workflow_id"] == waiting["workflow_id"]
        assert demo.receipt_count(due) == 1
        demo.report.update(completed=True, finished_at=now())
        demo.report["scenarios"] = {
            "referral_timeout": {"result": "passed", "seconds": args.referral_seconds,
                                 "deadline": waiting["referral_deadline"], "status": expired["referral_status"]},
            "followup_due": {"result": "passed", "seconds": args.followup_seconds,
                             "status": due["followup_status"], "draft_available": bool(due.get("followup_draft")),
                             "network_message_sends": 0},
            "workflow": {"workflow_id": due["workflow_id"], "application_id": due["id"],
                         "sandbox_submissions": demo.receipt_count(due), "timeline": timeline}}
        print(f"Verified real timer expiry; evidence: {demo.output}", flush=True)
    except Exception as exc:
        demo.report["failure"] = {"type": type(exc).__name__, "message": str(exc), "at": now()}
        raise
    finally:
        if not args.keep_running:
            demo.stop_owned_worker("timer_verification_finished")
        demo.save()
        for handle in demo.logs:
            handle.close()


if __name__ == "__main__":
    main()
