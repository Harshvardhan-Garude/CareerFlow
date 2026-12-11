"""Narrow HTTP regressions from privacy/recovery review; no external IO."""
import pytest

from test_v2_api import HEADERS, event, http, start_fixture


@pytest.mark.parametrize("identifier", ["event_id", "message_id"])
def test_http_external_response_identifier_is_idempotent(http, identifier):
    client, _ = http
    run = start_fixture(client)
    run_id = run["id"]
    event(client, run_id, "referral_sent")
    event(client, run_id, "referral_response", {"id": "dedup-referral", "mode": "FIXTURE"})
    current = client.get(f"/api/v2/runs/{run_id}").json()["run"]
    event(client, run_id, "approval", {"version": current["version"], "approved": True})
    event(client, run_id, "manual_applied", {"version": current["version"], "confirmation": True})
    payload = {identifier: "stable-response", "type": "INTERVIEW", "mode": "FIXTURE"}
    first = event(client, run_id, "response", payload)
    second = event(client, run_id, "response", payload)
    assert first["result"]["event_ref"] == second["result"]["event_ref"]
    detail = client.get(f"/api/v2/runs/{run_id}").json()
    records = [entry for entry in detail["timeline"]
               if entry["event"] == "mail_event" and entry["details"].get("event_id") == "stable-response"]
    assert len(records) == 1
    assert detail["run"]["followup_status"] == "CANCELLED"
