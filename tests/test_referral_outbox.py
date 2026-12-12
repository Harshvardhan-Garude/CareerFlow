from types import SimpleNamespace
import pytest
from careerflow.referral_workflows import ReferralWorkflowEngine, EVENT_NAME

@pytest.mark.parametrize("terminal",["CLOSED","INTERVIEWING","REJECTED","OFFER"])
def test_terminal_event_is_retained_locally_and_does_not_block_other_run(terminal):
    pending=[{"id":"late","run_id":"done"},{"id":"next","run_id":"active"}]
    runs={"done":{"id":"done","status":terminal,"scheduled":True,"workflow_id":"cf-referral-done"},
          "active":{"id":"active","status":"WAITING_FOR_REFERRAL","scheduled":True,"workflow_id":"cf-referral-active"}}
    local,calls=[],[]
    def delivered(identity):pending[:]=[item for item in pending if item["id"]!=identity]
    service=SimpleNamespace(pending_events=lambda _:list(pending),run=lambda identity:runs[identity],
                            apply_event=lambda identity,event:local.append((identity,event)),delivered=delivered)
    engine=ReferralWorkflowEngine(service,mode="diagrid")
    engine.client=SimpleNamespace(raise_workflow_event=lambda identity,name,data:calls.append((identity,name,data)))
    engine.flush_events();engine.flush_events()
    assert local==[("done","late")]
    assert calls==[("cf-referral-active",EVENT_NAME,{"event_ref":"next"})]
    assert pending==[]
