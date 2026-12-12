"""Opt-in daily V3 coordination, isolated from existing automations.

No schedule is activated by construction. Configured research-credit caps are
not represented as enforced: only zero-credit official ATS discovery and
bounded read-only mail can currently be enabled. Private model work is absent.
"""
from __future__ import annotations

from contextlib import contextmanager
from copy import deepcopy
from datetime import datetime, time, timedelta, timezone
import hashlib
import json
from pathlib import Path
import re
import sqlite3
import threading
from uuid import uuid4
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


UTC = timezone.utc
WORKFLOW_NAME = "careerflow.daily.v3"
DEFAULT_CONFIG = {
    "timezone": "America/Los_Angeles", "local_time": "10:00",
    "discovery_enabled": True, "mailbox_enabled": True, "company_ids": [],
    "max_companies": 4, "per_company_limit": 20, "shortlist_limit": 10,
    "alert_limit": 10, "response_limit": 5, "lookback_days": 7,
    "provider_mode": "OFFICIAL_ATS_ONLY",
    "provider_credit_caps": {"direct_firecrawl": 0, "nasiko_gateway": 0, "models": 0},
}
STAGES = ("plan", "claim", "child_gate", "child_done", "finish")


def _digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _parse(value):
    result = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if result.tzinfo is None:
        raise ValueError("An explicit timezone is required")
    return result.astimezone(UTC)


def next_daily_tick(after, local_time="10:00", timezone_name="America/Los_Angeles"):
    """Strictly future UTC instant. Fall-back uses first occurrence only;
    spring-forward gaps move to the first valid minute on the same local day.
    """
    if after.tzinfo is None or not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", local_time):
        raise ValueError("Use a timezone-aware clock and HH:MM local time")
    try:
        zone = ZoneInfo(timezone_name)
    except ZoneInfoNotFoundError:
        raise ValueError("TZDATA_REQUIRED") from None
    after = after.astimezone(UTC)
    hour, minute = map(int, local_time.split(":"))
    for day_offset in range(370):
        day = after.astimezone(zone).date() + timedelta(days=day_offset)
        naive = datetime.combine(day, time(hour, minute))
        for shift in range(181):
            wall = naive + timedelta(minutes=shift)
            if wall.date() != day:
                break
            candidate = wall.replace(tzinfo=zone, fold=0).astimezone(UTC)
            if candidate.astimezone(zone).replace(tzinfo=None) != wall:
                continue
            if candidate > after:
                return candidate
            break
    raise ValueError("NO_VALID_DAILY_TICK")


class V3ScheduleService:
    def __init__(self, discovery, mail, data_dir=None, clock=None):
        self.discovery, self.mail = discovery, mail
        self.directory = Path(data_dir or discovery.directory.parent / "v3-schedule")
        self.directory.mkdir(parents=True, exist_ok=True)
        self.path = self.directory / "v3-schedule.sqlite3"
        self.clock = clock or (lambda: datetime.now(UTC))
        self._lock = threading.RLock()
        with self._db() as db:
            db.executescript("""
            CREATE TABLE IF NOT EXISTS records(kind TEXT,id TEXT,data TEXT,PRIMARY KEY(kind,id));
            """)
            if not self._get(db, "control", "daily"):
                self._put(db, "control", "daily", {"config": deepcopy(DEFAULT_CONFIG), "version": 1,
                          "schedule_enabled": False, "budget_approval": None, "active_schedule_id": None})

    @contextmanager
    def _db(self):
        db = sqlite3.connect(self.path, timeout=30)
        try:
            db.execute("PRAGMA journal_mode=WAL")
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    @staticmethod
    def _get(db, kind, identity):
        row = db.execute("SELECT data FROM records WHERE kind=? AND id=?", (kind, identity)).fetchone()
        return json.loads(row[0]) if row else None

    @staticmethod
    def _put(db, kind, identity, value):
        db.execute("INSERT INTO records VALUES(?,?,?) ON CONFLICT(kind,id) DO UPDATE SET data=excluded.data",
                   (kind, identity, json.dumps(value)))

    def _source_config(self, config):
        companies = {c["id"]: c for c in self.discovery.source.watchlist(True)}
        return [{key: companies.get(cid, {}).get(key) for key in ("id", "ats", "board_id", "careers_url")}
                for cid in config["company_ids"]]

    def _fingerprint(self, config):
        return _digest({"config": config, "sources": self._source_config(config)})

    def _execution_blocker(self, config):
        if config["provider_mode"] != "OFFICIAL_ATS_ONLY":
            return "PAID_PROVIDER_CYCLE_ENFORCEMENT_UNAVAILABLE"
        if any(config["provider_credit_caps"].values()):
            return "ONLY_ZERO_RESEARCH_AND_MODEL_CREDITS_SUPPORTED"
        if config["discovery_enabled"]:
            if not config["company_ids"]:
                return "SELECT_CONFIGURED_COMPANIES"
            if any(row["ats"] not in {"greenhouse", "ashby", "lever", "lever-eu"} for row in self._source_config(config)):
                return "SCHEDULED_DISCOVERY_REQUIRES_OFFICIAL_ATS"
        if not config["discovery_enabled"] and not (config["mailbox_enabled"] and (config["alert_limit"] or config["response_limit"])):
            return "NO_ACTIONS_ENABLED"
        return None

    def get_config(self):
        with self._db() as db:
            control = self._get(db, "control", "daily")
            schedule = self._get(db, "schedule", control["active_schedule_id"]) if control["active_schedule_id"] else None
        fingerprint = self._fingerprint(control["config"])
        approval = control["budget_approval"]
        approved = bool(approval and approval["config_digest"] == fingerprint)
        try:
            next_tick = next_daily_tick(self.clock(), control["config"]["local_time"], control["config"]["timezone"]).isoformat()
            timezone_error = None
        except ValueError as exc:
            next_tick, timezone_error = None, str(exc)
        return {**control, "config_digest": fingerprint, "budget_approved": approved,
                "schedule_enabled": control["schedule_enabled"] and approved,
                "next_tick_preview_utc": next_tick, "persisted_next_tick_utc": (schedule or {}).get("next_tick_utc"),
                "execution_blocker": timezone_error or self._execution_blocker(control["config"]),
                "execution_verification": "LOCAL_TESTED_NOT_LIVE_VERIFIED",
                "private_analysis_enabled": False, "mailbox_mutations": 0, "existing_automations_modified": False}

    def save_config(self, config):
        if not isinstance(config, dict) or set(config) - set(DEFAULT_CONFIG):
            raise ValueError("Use only supported daily configuration fields")
        with self._lock, self._db() as db:
            control = self._get(db, "control", "daily")
            value = {**control["config"], **deepcopy(config)}
            if value["timezone"] != "America/Los_Angeles":
                raise ValueError("The current daily coordinator supports America/Los_Angeles")
            next_daily_tick(self.clock(), value["local_time"], value["timezone"])
            for flag in ("discovery_enabled", "mailbox_enabled"):
                if type(value[flag]) is not bool:
                    raise ValueError("Discovery and mailbox flags must be booleans")
            for field, low, high in (("max_companies", 1, 12), ("per_company_limit", 1, 30), ("shortlist_limit", 1, 10),
                                     ("alert_limit", 0, 10), ("response_limit", 0, 5), ("lookback_days", 1, 7)):
                if type(value[field]) is not int or not low <= value[field] <= high:
                    raise ValueError("Daily limits exceed the supported bounded scope")
            if not isinstance(value["company_ids"], list) or any(not isinstance(cid, str) for cid in value["company_ids"]):
                raise ValueError("Choose configured company IDs")
            value["company_ids"] = sorted(set(value["company_ids"]))
            if len(value["company_ids"]) > value["max_companies"]:
                raise ValueError("Selected companies exceed the per-cycle limit")
            known = {c["id"] for c in self.discovery.source.watchlist(True)}
            if set(value["company_ids"]) - known:
                raise ValueError("Choose companies already configured in the watchlist")
            if value["provider_mode"] not in {"OFFICIAL_ATS_ONLY", "DIRECT_FIRECRAWL", "NASIKO_GATEWAY"}:
                raise ValueError("Unknown provider mode")
            caps = value["provider_credit_caps"]
            if not isinstance(caps, dict) or set(caps) != {"direct_firecrawl", "nasiko_gateway", "models"}:
                raise ValueError("Explicit direct, gateway and model caps are required")
            if any(type(cap) is not int or not 0 <= cap <= 50 for cap in caps.values()) or caps["models"] != 0:
                raise ValueError("Research request caps must be bounded; scheduled model calls are always zero")
            if value != control["config"]:
                control.update(config=value, version=control["version"]+1, schedule_enabled=False, budget_approval=None)
                self._put(db, "control", "daily", control)
        return self.get_config()

    def approve_budget(self, config_digest, *, confirmed=False):
        if confirmed is not True:
            raise ValueError("Explicit approval of this exact schedule and provider budget is required")
        with self._lock, self._db() as db:
            control = self._get(db, "control", "daily")
            if config_digest != self._fingerprint(control["config"]):
                raise ValueError("The schedule or company source configuration changed")
            control["budget_approval"] = {"config_digest": config_digest, "approved_at": self.clock().isoformat(),
                                          "scope": "Bounded public discovery and read-only mail; zero private model calls"}
            self._put(db, "control", "daily", control)
        return self.get_config()

    def set_enabled(self, enabled, config_digest=None, *, confirmed=False):
        if type(enabled) is not bool:
            raise ValueError("schedule_enabled must be a boolean")
        with self._lock, self._db() as db:
            control = self._get(db, "control", "daily")
            if enabled:
                digest = self._fingerprint(control["config"])
                if confirmed is not True or config_digest != digest or (control["budget_approval"] or {}).get("config_digest") != digest:
                    raise ValueError("Explicit enablement and separate current budget approval are required")
                blocker = self._execution_blocker(control["config"])
                if blocker:
                    raise ValueError(blocker)
                next_daily_tick(self.clock(), control["config"]["local_time"], control["config"]["timezone"])
            control["schedule_enabled"] = enabled
            self._put(db, "control", "daily", control)
        return self.get_config()

    def create_schedule(self):
        with self._lock, self._db() as db:
            control = self._get(db, "control", "daily")
            if not self._authorized(control):
                raise ValueError("SCHEDULE_DISABLED_OR_UNAPPROVED")
            old = self._get(db, "schedule", control["active_schedule_id"]) if control["active_schedule_id"] else None
            fingerprint = self._fingerprint(control["config"])
            if old and old["config_digest"] == fingerprint and old["status"] not in {"STOPPED", "BLOCKED"}:
                return old
            identity = uuid4().hex
            value = {"id": identity, "workflow_id": "cf-v3-daily-"+identity, "config_digest": fingerprint,
                     "config": control["config"], "status": "CREATED", "active_cycle_id": None, "next_tick_utc": None}
            control["active_schedule_id"] = identity
            self._put(db, "schedule", identity, value)
            self._put(db, "control", "daily", control)
            return value

    def _authorized(self, control, schedule=None):
        fingerprint = self._fingerprint(control["config"])
        return bool(control["schedule_enabled"] and (control["budget_approval"] or {}).get("config_digest") == fingerprint
                    and not self._execution_blocker(control["config"])
                    and (schedule is None or (schedule["config_digest"] == fingerprint and control["active_schedule_id"] == schedule["id"])))

    def schedule(self, identity):
        with self._db() as db:
            value = self._get(db, "schedule", identity)
        if value is None:
            raise ValueError("Unknown daily coordinator")
        return value

    def cycles(self):
        with self._db() as db:
            return [json.loads(row[0]) for row in db.execute("SELECT data FROM records WHERE kind='cycle' ORDER BY rowid DESC")]

    def _envelope(self, schedule, status, cycle=None, error=None):
        return {"ok": error is None, "schedule_id": schedule["id"], "status": status, "error_code": error,
                "cycle_id": (cycle or {}).get("id"), "next_tick_utc": (cycle or {}).get("due_at"),
                "children": (cycle or {}).get("children", []) if status == "READY" else [],
                "result_ref": (cycle or {}).get("id") or schedule["id"]}

    def run_activity(self, schedule_id, stage, cycle_id=None, child_id=None, result_status=None):
        if stage not in STAGES:
            raise ValueError("Unsupported daily activity")
        with self._lock, self._db() as db:
            schedule = self._get(db, "schedule", schedule_id)
            if not schedule:
                raise ValueError("Unknown daily coordinator")
            control = self._get(db, "control", "daily")
            if not self._authorized(control, schedule):
                schedule["status"] = "STOPPED"
                self._put(db, "schedule", schedule_id, schedule)
                return self._envelope(schedule, "STOPPED", error="CONFIG_DISABLED_CHANGED_OR_UNAPPROVED")
            cycle = self._get(db, "cycle", cycle_id) if cycle_id else None
            if stage == "plan":
                cycle = self._get(db, "cycle", schedule["active_cycle_id"]) if schedule["active_cycle_id"] else None
                if cycle is None:
                    config = schedule["config"]
                    after = max(self.clock(), _parse(schedule["last_due_at"])) if schedule.get("last_due_at") else self.clock()
                    due = next_daily_tick(after, config["local_time"], config["timezone"])
                    cycle = {"id": uuid4().hex, "schedule_id": schedule_id, "due_at": due.isoformat(), "status": "WAITING", "children": [], "results": {}}
                    schedule.update(active_cycle_id=cycle["id"], next_tick_utc=cycle["due_at"], status="WAITING")
                    self._put(db, "cycle", cycle["id"], cycle)
                    self._put(db, "schedule", schedule_id, schedule)
                return self._envelope(schedule, "WAITING", cycle)
            if not cycle or cycle["schedule_id"] != schedule_id:
                raise ValueError("Cycle does not belong to this coordinator")
            if stage == "claim":
                if cycle["status"] == "READY":
                    return self._envelope(schedule, "READY", cycle)
                if cycle["status"] != "WAITING":
                    return self._envelope(schedule, "BLOCKED", cycle, "CYCLE_PREPARATION_REQUIRES_REVIEW")
                if self.clock() + timedelta(seconds=1) < _parse(cycle["due_at"]):
                    return self._envelope(schedule, "WAITING", cycle, "TICK_NOT_DUE")
                cycle["status"] = "PREPARING"
                self._put(db, "cycle", cycle_id, cycle)
                # Commit the local creation barrier before touching child stores.
                db.commit()
                config, children = schedule["config"], []
                try:
                    if config["discovery_enabled"]:
                        batch = self.discovery.create_batch(config["company_ids"], profile_id="private",
                                  per_company_limit=config["per_company_limit"], shortlist_limit=config["shortlist_limit"])
                        children.append({"kind": "discovery", "workflow_name": "careerflow.discovery.v3", "workflow_id": batch["workflow_id"], "batch_id": batch["id"]})
                    if config["mailbox_enabled"]:
                        for purpose, limit in (("linkedin_alerts", config["alert_limit"]), ("application_responses", config["response_limit"])):
                            if not limit:
                                continue
                            batch = self.mail.create_batch(purpose=purpose, profile_id="private", max_messages=limit, days=config["lookback_days"])
                            children.append({"kind": "mail", "workflow_name": "careerflow.mailbox.v3", "workflow_id": batch["workflow_id"], "batch_id": batch["id"]})
                except Exception:
                    cycle.update(status="BLOCKED", children=children)
                    schedule["status"] = "BLOCKED"
                    self._put(db, "cycle", cycle_id, cycle)
                    self._put(db, "schedule", schedule_id, schedule)
                    return self._envelope(schedule, "BLOCKED", cycle, "CHILD_PREPARATION_REQUIRES_REVIEW")
                cycle.update(status="READY", children=children)
                schedule["status"] = "RUNNING"
            elif stage in {"child_gate", "child_done"}:
                if child_id not in {item["batch_id"] for item in cycle["children"]}:
                    raise ValueError("Unknown cycle child")
                if stage == "child_gate":
                    child = next(item for item in cycle["children"] if item["batch_id"] == child_id)
                    child_service = self.discovery if child["kind"] == "discovery" else self.mail
                    child_service.mark_scheduled(child_id)
                    return self._envelope(schedule, "CHILD_AUTHORIZED", cycle)
                cycle["results"][child_id] = result_status if result_status in {"COMPLETE", "PARTIAL", "FAILED", "BLOCKED"} else "FAILED"
            else:
                if any(child["batch_id"] not in cycle["results"] for child in cycle["children"]):
                    return self._envelope(schedule, "BLOCKED", cycle, "CHILDREN_NOT_FINISHED")
                cycle["status"] = "COMPLETE" if all(value == "COMPLETE" for value in cycle["results"].values()) else "PARTIAL"
                schedule.update(status="WAITING", active_cycle_id=None, next_tick_utc=None, last_due_at=cycle["due_at"])
            self._put(db, "cycle", cycle_id, cycle)
            self._put(db, "schedule", schedule_id, schedule)
            return self._envelope(schedule, "READY" if stage == "claim" else cycle["status"], cycle)


class V3ScheduleWorkflowEngine:
    def __init__(self, service, host_engine=None, mode=None):
        self.service, self.host = service, host_engine
        self.mode = mode or (host_engine.mode if host_engine else "local")
        if self.mode not in {"local", "diagrid"} or host_engine and (host_engine.started or host_engine.mode != self.mode):
            raise ValueError("Attach the daily coordinator before the shared worker starts")
        self.client = self.workflow = None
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
                    return self.service.run_activity(stage=name, **item)
                return activity
            runtime.register_activity(make_activity(stage), name="careerflow.v3.daily."+stage)

        def orchestrate(ctx, item):
            base = {"schedule_id": item["schedule_id"]}
            planned = yield ctx.call_activity("careerflow.v3.daily.plan", input=base)
            if not planned["ok"]:
                return planned
            ctx.set_custom_status(json.dumps({"phase": "WAITING", "next_tick_utc": planned["next_tick_utc"]}))
            yield ctx.create_timer(_parse(planned["next_tick_utc"]))
            cycle = {**base, "cycle_id": planned["cycle_id"]}
            claimed = yield ctx.call_activity("careerflow.v3.daily.claim", input=cycle)
            if not claimed["ok"]:
                return claimed
            for child in claimed["children"]:
                gate = yield ctx.call_activity("careerflow.v3.daily.child_gate", input={**cycle, "child_id": child["batch_id"]})
                if not gate["ok"]:
                    return gate
                try:
                    result = yield ctx.call_child_workflow(child["workflow_name"], instance_id=child["workflow_id"], input={"batch_id": child["batch_id"]})
                    status = result.get("status", "FAILED")
                except Exception:
                    status = "FAILED"
                yield ctx.call_activity("careerflow.v3.daily.child_done", input={**cycle, "child_id": child["batch_id"], "result_status": status})
            finished = yield ctx.call_activity("careerflow.v3.daily.finish", input=cycle)
            if not finished["ok"]:
                return finished
            ctx.continue_as_new(base)
        self.workflow = orchestrate
        runtime.register_workflow(orchestrate, name=WORKFLOW_NAME)

    def start(self):
        schedule = self.service.create_schedule()
        if self.mode == "diagrid":
            if not self.client:
                raise RuntimeError("Attach to the shared running worker first")
            if self.client.get_workflow_state(schedule["workflow_id"]) is None:
                self.client.schedule_new_workflow(self.workflow, instance_id=schedule["workflow_id"], input={"schedule_id": schedule["id"]})
        else:
            self.service.run_activity(schedule["id"], "plan")
        return schedule["workflow_id"]

    def tick(self):
        """Explicit local simulator. No sleep, provider polling or auto-start."""
        if self.mode != "local":
            return None
        config = self.service.get_config()
        if not config["schedule_enabled"] or not config["active_schedule_id"]:
            return None
        identity = config["active_schedule_id"]
        planned = self.service.run_activity(identity, "plan")
        if not planned["ok"] or _parse(planned["next_tick_utc"]) > self.service.clock():
            return planned
        claimed = self.service.run_activity(identity, "claim", planned["cycle_id"])
        if not claimed["ok"]:
            return claimed
        from .v3_workflows import discovery_plan, mailbox_plan
        for child in claimed["children"]:
            gate = self.service.run_activity(identity, "child_gate", planned["cycle_id"], child["batch_id"])
            if not gate["ok"]:
                return gate
            service = self.service.discovery if child["kind"] == "discovery" else self.service.mail
            plan = discovery_plan() if child["kind"] == "discovery" else mailbox_plan()
            result = None
            try:
                while True:
                    command = plan.send(result)
                    result = service.run_activity(child["batch_id"], command["stage"], command["unit_id"])
            except StopIteration as done:
                status = done.value.get("status", "FAILED")
            except Exception:
                status = "FAILED"
            self.service.run_activity(identity, "child_done", planned["cycle_id"], child["batch_id"], status)
        return self.service.run_activity(identity, "finish", planned["cycle_id"])
