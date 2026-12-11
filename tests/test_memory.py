from concurrent.futures import ThreadPoolExecutor

import pytest

from careerflow.memory import GraphMemory


def snapshot():
    return {
        "candidate": {"id": "synthetic", "name": "Synthetic Candidate", "skills": ["Python"], "evidence": [
            {"id": "ev-1", "kind": "project", "claim": "Built a Python API.", "skills": ["Python"], "verified": True},
        ]},
        "jobs": [{"id": "job-1", "company_id": "company", "company": "Fixture Company"}],
        "policies": [{"id": "policy-1", "company_id": "company", "application_limit": 3}],
        "contacts": [{"id": "contact-1", "company_id": "company", "name": "Synthetic Contact", "verified": True}],
        "applications": [{"id": "app-1", "job_id": "job-1", "version": 1, "resume_markdown": "Verified bullet."}],
        "interactions": [{"id": "int-1", "application_id": "app-1", "kind": "referral"}],
    }


@pytest.mark.parametrize("mode", ["relate", "local"])
def test_memory_relationship_queries_persist_across_reopen(tmp_path, mode):
    path = tmp_path / "memory.rl"
    memory = GraphMemory(path, mode)
    memory.sync_snapshot(snapshot())
    assert memory.evidence_for_candidate("synthetic")[0]["id"] == "ev-1"
    assert memory.contacts_for_company("synthetic", "company")[0]["id"] == "contact-1"
    assert memory.contacts_for_company("someone-else", "company") == []
    assert memory.policy_for_company("company")["application_limit"] == 3
    assert memory.applications_for_candidate("synthetic")[0]["id"] == "app-1"
    assert memory.stats()["relationships"] >= 9
    memory.close()
    memory = GraphMemory(path, mode)
    assert memory.evidence_for_candidate("synthetic")[0]["claim"] == "Built a Python API."
    memory.close()


def test_relate_uses_owner_thread_for_concurrent_callers_and_parameters(tmp_path):
    memory = GraphMemory(tmp_path / "memory.rl")
    try:
        memory.sync_snapshot(snapshot())
        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(lambda _: memory.evidence_for_candidate("synthetic"), range(8)))
        assert all(result[0]["id"] == "ev-1" for result in results)
        assert memory.evidence_for_candidate("synthetic'}) DETACH DELETE n //") == []
        assert memory.stats()["nodes"] > 0
    finally:
        memory.close()


def test_projection_refresh_removes_stale_contacts(tmp_path):
    memory = GraphMemory(tmp_path / "memory.rl")
    try:
        data = snapshot()
        memory.sync_snapshot(data)
        data["contacts"] = []
        memory.sync_snapshot(data)
        assert memory.contacts_for_company("synthetic", "company") == []
        assert memory.policy_for_company("company")["application_limit"] == 3
    finally:
        memory.close()
