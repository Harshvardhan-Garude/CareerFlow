from copy import deepcopy
from datetime import datetime, timezone
import json
from types import SimpleNamespace

import pytest

from careerflow.v3_schedule import V3ScheduleService, V3ScheduleWorkflowEngine, next_daily_tick


UTC = timezone.utc


def dt(value):
    return datetime.fromisoformat(value).replace(tzinfo=UTC)


class ChildService:
    def __init__(self, path, kind):
        self.directory, self.kind = path, kind
        self.created, self.calls, self.states = [], [], {}
        self.companies = [{"id": "acme", "ats": "ashby", "board_id": "acme", "careers_url": "https://jobs.ashbyhq.com/acme"}]
        self.source = SimpleNamespace(watchlist=lambda *args: deepcopy(self.companies))
        self.fail_creation = False

    def create_batch(self, *args, **kwargs):
        if self.fail_creation:
            raise RuntimeError("Private credential detail must not leave activity")
        value = {"id": self.kind+str(len(self.created)+1), "workflow_id": "cf-v3-"+self.kind+str(len(self.created)+1)}
        self.created.append((value, args, kwargs))
        return value

    def mark_scheduled(self, identity):
        self.states[identity] = "RUNNING"

    def run_activity(self, batch_id, stage, unit_id=None):
        self.calls.append((batch_id, stage, unit_id))
        return {"ok": True, "unit_ids": [], "status": "COMPLETE" if stage == "finalize" else "READY"}


def setup(tmp_path):
    clock = [dt("2026-03-07T17:00:00")]
    discovery, mail = ChildService(tmp_path / "discovery", "discovery"), ChildService(tmp_path / "mail", "mail")
    service = V3ScheduleService(discovery, mail, tmp_path / "schedule", clock=lambda: clock[0])
    return service, discovery, mail, clock


def approved(service):
    config = service.save_config({"company_ids": ["acme"]})
    service.approve_budget(config["config_digest"], confirmed=True)
    return service.set_enabled(True, config["config_digest"], confirmed=True)


def test_default_is_disabled_and_cannot_start_or_fetch(tmp_path):
    service, discovery, mail, _ = setup(tmp_path)
    value = service.get_config()
    assert not value["schedule_enabled"] and not value["budget_approved"]
    assert value["config"]["local_time"] == "10:00" and value["config"]["timezone"] == "America/Los_Angeles"
    assert value["execution_verification"] == "LOCAL_TESTED_NOT_LIVE_VERIFIED"
    engine = V3ScheduleWorkflowEngine(service, mode="local")
    with pytest.raises(ValueError, match="DISABLED_OR_UNAPPROVED"):
        engine.start()
    assert engine.tick() is None and not discovery.created and not mail.created


def test_exact_config_budget_and_enablement_are_separate_and_invalidated(tmp_path):
    service, _, _, _ = setup(tmp_path)
    cfg = service.save_config({"company_ids": ["acme"]})
    with pytest.raises(ValueError): service.approve_budget(cfg["config_digest"])
    with pytest.raises(ValueError): service.set_enabled(True, cfg["config_digest"], confirmed=True)
    service.approve_budget(cfg["config_digest"], confirmed=True)
    assert not service.get_config()["schedule_enabled"]
    with pytest.raises(ValueError): service.set_enabled(True, cfg["config_digest"])
    service.set_enabled(True, cfg["config_digest"], confirmed=True)
    changed = service.save_config({"local_time": "10:05"})
    assert not changed["budget_approved"] and not changed["schedule_enabled"]
    with pytest.raises(ValueError): service.approve_budget(cfg["config_digest"], confirmed=True)


@pytest.mark.parametrize("after,expected", [
    ("2026-03-07T18:00:00", "2026-03-08T17:00:00"),
    ("2026-10-31T17:00:00", "2026-11-01T18:00:00"),
    ("2026-12-11T18:00:00", "2026-12-12T18:00:00"),
])
def test_ten_am_is_dst_safe(after, expected):
    assert next_daily_tick(dt(after)) == dt(expected)


def test_nonexistent_time_shifts_to_first_valid_minute_and_fold_runs_once():
    assert next_daily_tick(dt("2026-03-08T08:00:00"), "02:30") == dt("2026-03-08T10:00:00")
    assert next_daily_tick(dt("2026-11-01T07:00:00"), "01:30") == dt("2026-11-01T08:30:00")
    assert next_daily_tick(dt("2026-11-01T08:31:00"), "01:30") == dt("2026-11-02T09:30:00")


def test_persisted_tick_and_child_ids_survive_restart_without_new_batches(tmp_path):
    service, discovery, mail, clock = setup(tmp_path)
    approved(service)
    schedule = service.create_schedule()
    planned = service.run_activity(schedule["id"], "plan")
    restored = V3ScheduleService(discovery, mail, service.directory, clock=lambda: clock[0])
    clock[0] = dt("2026-03-07T19:00:00")
    replay = restored.run_activity(schedule["id"], "plan")
    assert replay == planned  # Does not silently move a missed timer to tomorrow.
    claimed = restored.run_activity(schedule["id"], "claim", planned["cycle_id"])
    assert claimed["status"] == "READY" and len(claimed["children"]) == 3
    assert restored.run_activity(schedule["id"], "claim", planned["cycle_id"]) == claimed
    assert len(discovery.created) == 1 and len(mail.created) == 2
    assert [row[2]["max_messages"] for row in mail.created] == [10, 5]
    assert all(row[2]["days"] == 7 for row in mail.created)


def test_preparing_crash_never_creates_a_second_child_batch(tmp_path):
    service, discovery, mail, clock = setup(tmp_path)
    approved(service); schedule = service.create_schedule()
    planned = service.run_activity(schedule["id"], "plan")
    clock[0] = dt("2026-03-07T18:00:00")
    with service._db() as db:
        cycle = service._get(db, "cycle", planned["cycle_id"])
        cycle["status"] = "PREPARING"
        service._put(db, "cycle", cycle["id"], cycle)
    result = service.run_activity(schedule["id"], "claim", planned["cycle_id"])
    assert result["error_code"] == "CYCLE_PREPARATION_REQUIRES_REVIEW"
    assert not discovery.created and not mail.created


def test_disable_or_source_edit_blocks_child_execution(tmp_path):
    service, discovery, _, clock = setup(tmp_path)
    approved(service); schedule = service.create_schedule()
    planned = service.run_activity(schedule["id"], "plan")
    clock[0] = dt("2026-03-07T18:00:00")
    claimed = service.run_activity(schedule["id"], "claim", planned["cycle_id"])
    assert not discovery.states  # Preparing a child does not execute or activate it.
    discovery.companies[0]["board_id"] = "different-employer"
    assert not service.get_config()["budget_approved"] and not service.get_config()["schedule_enabled"]
    result = service.run_activity(schedule["id"], "child_gate", planned["cycle_id"], claimed["children"][0]["batch_id"])
    assert result["status"] == "STOPPED"
    assert not discovery.calls
    assert not discovery.states


def test_paid_provider_caps_are_never_misrepresented_as_enforced(tmp_path):
    service, _, _, _ = setup(tmp_path)
    cfg = service.save_config({"company_ids": ["acme"], "provider_mode": "DIRECT_FIRECRAWL",
                               "provider_credit_caps": {"direct_firecrawl": 3, "nasiko_gateway": 0, "models": 0}})
    service.approve_budget(cfg["config_digest"], confirmed=True)
    with pytest.raises(ValueError, match="ENFORCEMENT_UNAVAILABLE"):
        service.set_enabled(True, cfg["config_digest"], confirmed=True)
    assert not service.get_config()["schedule_enabled"]
    with pytest.raises(ValueError):
        service.save_config({"provider_credit_caps": {"direct_firecrawl": 0, "nasiko_gateway": 0, "models": 1}})


def test_local_clock_driven_cycle_runs_once_then_plans_next_day(tmp_path):
    service, discovery, mail, clock = setup(tmp_path)
    approved(service)
    engine = V3ScheduleWorkflowEngine(service, mode="local")
    engine.start()
    assert engine.tick()["status"] == "WAITING" and not discovery.created
    clock[0] = dt("2026-03-07T18:00:00")
    assert engine.tick()["status"] == "COMPLETE"
    assert len(discovery.created) == 1 and len(mail.created) == 2
    next_tick = engine.tick()
    assert next_tick["next_tick_utc"] == "2026-03-08T17:00:00+00:00"
    assert len(discovery.created) == 1
    service.set_enabled(False)
    clock[0] = dt("2026-03-08T17:00:00")
    assert engine.tick() is None and len(discovery.created) == 1


def test_native_coordinator_uses_persistent_timer_and_opaque_child_inputs(tmp_path):
    service, discovery, mail, clock = setup(tmp_path)
    approved(service); schedule = service.create_schedule()
    engine = V3ScheduleWorkflowEngine(service, mode="diagrid")
    activities, workflows, children, timers, continued = {}, {}, [], [], []
    runtime = SimpleNamespace(register_activity=lambda fn, name: activities.update({name: fn}),
                              register_workflow=lambda fn, name: workflows.update({name: fn}))
    engine.register(runtime, object())
    assert set(workflows) == {"careerflow.daily.v3"}
    class Context:
        def set_custom_status(self, value):
            assert "private" not in value and "acme" not in value
        def call_activity(self, name, input):
            result = activities[name](None, input)
            assert "acme" not in json.dumps(result) and "private" not in json.dumps(result)
            return result
        def create_timer(self, deadline):
            timers.append(deadline); clock[0] = deadline
            return "timer-fired"
        def call_child_workflow(self, name, *, input, instance_id):
            children.append((name, input, instance_id))
            assert set(input) == {"batch_id"}
            return {"ok": True, "status": "COMPLETE"}
        def continue_as_new(self, value):
            continued.append(value)
    gen, result = engine.workflow(Context(), {"schedule_id": schedule["id"]}), None
    while True:
        try:
            result = gen.send(result)
        except StopIteration:
            break
    assert timers == [dt("2026-03-07T18:00:00")]
    assert [row[0] for row in children] == ["careerflow.discovery.v3", "careerflow.mailbox.v3", "careerflow.mailbox.v3"]
    assert continued == [{"schedule_id": schedule["id"]}]
    assert not discovery.calls and not mail.calls  # Child execution belongs to the native runtime.
