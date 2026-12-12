import copy
from datetime import datetime, timezone
import hashlib
import json

import pytest

from careerflow.memory import GraphMemory
from careerflow.v2 import V2Service
from careerflow.v3_research import V3ResearchService, _PublicResearchGraph


NOW = datetime(2026, 12, 11, tzinfo=timezone.utc)
NASIKO = {"agent": "careerflow-research", "state": "completed", "model_calls": 0, "version": "0.2.14",
          "session_id": "ses_public_test", "trace_id": "a" * 32, "request_key": "b" * 64}


class NoModel:
    provider = "offline"
    def structured(self, *args, **kwargs):
        raise AssertionError("Local research drafting must not call a model")


def write_manifest(path):
    text = "Rahul Example is our CTO. CEO Alex Example leads the company. Everyone starts with one or two phone interviews."
    sources = []
    for cid, host in (("ramp", "ramp.com"), ("palantir", "www.palantir.com")):
        identity = cid + "-official"
        url = "https://" + host + "/careers"
        n = NASIKO if cid == "ramp" else None
        artifact = {"provider": "nasiko-hosted" if n else "firecrawl-direct", "nasiko": n,
                    "documents": [{"url": url, "markdown": text}]}
        (path.parent / (identity + ".json")).write_text(json.dumps(artifact), encoding="utf-8")
        sources.append({"id": identity, "provider": artifact["provider"], "nasiko": n, "source_url": url,
                        "retrieved_at": NOW.isoformat(), "content_sha256": hashlib.sha256(text.encode()).hexdigest(),
                        "content_artifact": identity + ".json"})
    manifest = {"schema_version": 1, "mode": "LIVE_PUBLIC", "captured_at": NOW.isoformat(), "sources": sources,
                "policies": [], "contacts": []}
    for source in sources:
        cid = source["id"].split("-")[0]
        manifest["policies"].append({"company_id": cid, "status": "UNKNOWN", "source_url": source["source_url"],
                                     "source_excerpt": "No quota established from the bounded sources.", "researched_at": NOW.isoformat(),
                                     "policy_claims": [{"type": "INTERVIEW_PROCESS", "status": "OFFICIAL_SOURCE_VERIFIED",
                                                       "claim": "Phone interviews begin the process.", "source_url": source["source_url"],
                                                       "source_excerpt": "Everyone starts with one or two phone interviews.",
                                                       "verified_at": NOW.isoformat(), "scope": "General guidance"}]})
        manifest["contacts"].append({"id": cid + "-professional", "company_id": cid, "name": "Rahul Example" if cid == "ramp" else "Alex Example",
                                     "role": "Chief Technology Officer" if cid == "ramp" else "Chief Executive Officer",
                                     "source_url": source["source_url"], "source_excerpt": "Rahul Example is our CTO." if cid == "ramp" else "CEO Alex Example leads the company.",
                                     "verified_at": NOW.isoformat(), "relevance": "Public professional identity, no recruiting relationship."})
    path.write_text(json.dumps(manifest), encoding="utf-8")
    return manifest


@pytest.fixture
def context(tmp_path):
    svc = V2Service(tmp_path / "v2", llm=NoModel(), memory_factory=lambda p: GraphMemory(p, mode="local"), clock=lambda: NOW)
    profile = {"id": "private", "name": "Private Candidate", "email": "private@example.test", "skills": ["Python", "APIs"],
               "evidence": [{"id": "backend", "verified": True, "claim": "Built Python APIs for production integrations.", "skills": ["Python", "APIs"], "kind": "experience"},
                            {"id": "unverified", "verified": False, "claim": "Led a thousand engineers.", "skills": ["Python"]}],
               "contacts": [], "existing_applications": []}
    svc.upsert_profile(profile)
    jobs = {cid: svc.import_job({"id": cid + "-job", "company_id": cid, "company": cid.title(), "title": "Backend Engineer",
                                "requisition_id": "backend-1", "description": "Build Python APIs and integrations.", "requirements": ["Python", "APIs"],
                                "location": "New York, NY", "mode": "LIVE", "application_url": "https://" + cid + ".com/jobs/1"}) for cid in ("ramp", "palantir")}
    path = tmp_path / "manifest.json"
    write_manifest(path)
    research = V3ResearchService(svc, path, memory_mode="local")
    yield svc, research, jobs, path
    research.close()
    svc.close()


def test_import_is_idempotent_preserves_unknown_policy_and_contact_boundaries(context):
    svc, research, jobs, _ = context
    before = copy.deepcopy(svc.profile("private"))
    svc.save_policy("ramp", {"status": "VERIFIED", "mode": "FIXTURE", "application_limit": 3, "window_days": 30,
                             "source_url": "https://ramp.com/careers", "excerpt": "Synthetic test restriction.", "verified_at": NOW.isoformat()})
    first = research.import_manifest()
    assert research.import_manifest()["id"] == first["id"]
    assert first["nasiko_sessions"] == ["ses_public_test"]
    result = research.company_context("Ramp")
    assert result["policy"]["status"] == "UNKNOWN"
    assert result["policy"]["application_limit"] is None
    assert result["general_process"][0]["type"] == "INTERVIEW_PROCESS"
    assert result["sources"][0]["nasiko"] == NASIKO
    proposal = result["contacts"][0]
    assert proposal["source_role_verified"] is True
    assert not proposal["verified"] and not proposal["recipient_verified"] and not proposal["relationship_verified"]
    assert proposal["email"] is None
    assert svc.profile("private") == before
    assert svc.policy("ramp")["application_limit"] == 3


@pytest.mark.parametrize("kind", ["linkedin", "recruiter_intro", "referral"])
def test_local_drafts_use_verified_job_evidence_and_do_not_assume_relationship(context, kind):
    svc, research, jobs, _ = context
    research.import_manifest()
    result = research.draft(jobs["ramp"]["id"], kind=kind, contact_id="ramp-professional")
    assert result["send_status"] == "UNSENT" and result["model_calls"] == 0 and not result["external_transmission"]
    assert result["privacy_classification"] == "PRIVATE" and result["recipient_email"] is None
    assert result["addressing"] == "PUBLIC_NAME_ONLY" and result["confirmation_required"]
    assert not result["relationship_assumed"]
    assert {x["evidence_id"] for x in result["evidence_claims"]} == {"backend"}
    assert "thousand" not in result["text"] and "private@example.test" not in result["text"]
    assert result["selection"]["selected_ids"] == ["backend"]
    if kind == "linkedin":
        assert len(result["text"]) <= 300
    else:
        assert "Built Python APIs for production integrations." in result["text"]
    assert research.draft(jobs["ramp"]["id"], kind=kind, contact_id="ramp-professional")["id"] == result["id"]


def test_low_relevance_executive_is_unaddressed_and_cross_company_contact_rejected(context):
    _, research, jobs, _ = context
    research.import_manifest()
    result = research.draft(jobs["palantir"]["id"], kind="recruiter_intro", contact_id="palantir-professional")
    assert result["addressing"] == "UNADDRESSED" and result["recipient_name"] is None
    assert result["text"].startswith("Hello,")
    with pytest.raises(ValueError, match="does not belong"):
        research.draft(jobs["ramp"]["id"], contact_id="palantir-professional")


def test_import_cannot_smuggle_recipient_or_personal_relationship_verification(context):
    _, research, _, path = context
    data = json.loads(path.read_text())
    data["contacts"][0].update(email="invented@ramp.com", verified=True, relationship="old friend",
                               relationship_verified=True, recipient_verified=True, contact_channel="email")
    path.write_text(json.dumps(data), encoding="utf-8")
    research.import_manifest()
    contact = research.contact_proposals("ramp")[0]
    assert contact["email"] is None and contact["contact_channel"] is None
    assert not contact["verified"] and not contact["recipient_verified"] and not contact["relationship_verified"]
    assert contact["relationship"] == "PUBLIC_PROFESSIONAL_NO_PRIOR_RELATIONSHIP"


def test_no_relevant_verified_evidence_creates_no_claim_or_outreach_text(context):
    svc, research, jobs, _ = context
    research.import_manifest()
    profile = svc.profile("private")
    profile["evidence"] = []
    svc.upsert_profile(profile)
    result = research.draft(jobs["ramp"]["id"], kind="recruiter_intro")
    assert result["status"] == "NEEDS_INPUT" and result["text"] == "" and result["evidence_claims"] == []


def test_followup_needs_confirmed_manual_application_and_stops_after_response(context):
    svc, research, jobs, _ = context
    research.import_manifest()
    job_id = jobs["ramp"]["id"]
    assert research.draft(job_id, kind="followup")["missing_inputs"] == ["CONFIRMED_MANUAL_APPLICATION_REQUIRED"]
    run = svc.create_run(job_id, "private")
    with svc.store.transaction() as db:
        row = svc.store.get(db, "run", run["id"])
        row.update(applied_at=NOW.isoformat(), submission_method="MANUAL", status="APPLIED")
        svc.store.put(db, "run", row["id"], row)
    draft = research.draft(job_id, kind="followup")
    assert "following up on my application" in draft["text"]
    assert draft["application_reference"] == run["id"]
    with svc.store.transaction() as db:
        row["response_received"] = True
        svc.store.put(db, "run", row["id"], row)
    assert research.draft(job_id, kind="followup")["status"] == "NEEDS_INPUT"


def test_edits_mark_old_drafts_stale(context):
    svc, research, jobs, _ = context
    research.import_manifest()
    job_id = jobs["ramp"]["id"]
    research.draft(job_id)
    assert not research.drafts(job_id)[0]["stale"]
    profile = svc.profile("private")
    profile["evidence"][0]["claim"] = "Built and maintained Python APIs."
    svc.upsert_profile(profile)
    assert research.drafts(job_id)[0]["stale"]


@pytest.mark.parametrize("mutation", ["quota", "fake_name", "fake_excerpt", "fake_trace", "source_path", "fake_host"])
def test_rejects_unsupported_claims_or_provenance(context, mutation):
    _, research, _, path = context
    data = json.loads(path.read_text())
    if mutation == "quota": data["policies"][0]["application_limit"] = 99
    if mutation == "fake_name": data["contacts"][0]["name"] = "Invented Person"
    if mutation == "fake_excerpt": data["policies"][0]["policy_claims"][0]["source_excerpt"] = "Referrals are mandatory."
    if mutation == "fake_trace": data["sources"][0]["nasiko"]["trace_id"] = "f" * 32
    if mutation == "source_path": data["sources"][0]["content_artifact"] = "../../.env"
    if mutation == "fake_host": data["contacts"][0]["source_url"] = "https://attacker.example/people"
    path.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(ValueError): research.import_manifest()


def test_public_graph_has_researched_edges_not_personal_knows_relationship(context):
    _, research, _, _ = context
    research.import_manifest()
    result = research.company_context("ramp")
    nodes, edges = _PublicResearchGraph._projection(research._memory._snapshot)
    assert result["memory"]["provider"] == "json"
    assert any(relation == "RESEARCHED" for _, relation, _ in edges)
    assert all(relation != "KNOWS" for _, relation, _ in edges)
    assert all(n["label"] != "Candidate" for n in nodes.values())


def test_actual_relate_retrieves_public_company_contacts_and_policy(context):
    svc, _, _, path = context
    research = V3ResearchService(svc, path, memory_mode="relate")
    try:
        research.import_manifest()
        result = research.company_context("ramp")
        assert result["memory"]["provider"] == "Neo4j Relate"
        assert result["contacts"][0]["id"] == "ramp-professional"
        assert result["policy"]["status"] == "UNKNOWN"
        edges = research._memory._run(lambda: research._memory._conn.execute("MATCH ()-[r:KNOWS]->() RETURN count(r) AS n").fetchall())
        assert edges[0]["n"] == 0
    finally:
        research.close()
