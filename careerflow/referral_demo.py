"""Explicit synthetic-only fixtures for the native referral verification.

The public-committed case copies a sourced public professional and a committed
private Hunter result into the synthetic partition. Its public projection must
never expose the contact or address. No provider call occurs during creation.
"""
from datetime import timedelta
from .storage import digest

def create_referral_demo(service, case, *, job_id=None, contact_id=None, wait_seconds=120, followup_seconds=120):
    if case == "public_committed_hunter":
        if not job_id or not contact_id: raise ValueError("Choose an actual public opportunity and committed contact")
        source = service.contact(contact_id, "private")
        if not source.get("hunter_result_id"): raise ValueError("A committed Hunter result is required")
        with service._db() as db: hunter = service._get(db, "hunter_result", source["hunter_result_id"])
        if not hunter: raise ValueError("Committed Hunter artifact is missing")
        new_id = "synthetic-copy-"+digest(source["id"])[:20]
        contact = {**source, "id": new_id, "relationship_class": "PUBLIC_PROFESSIONAL", "relationship_confirmed": False, "source": "PUBLIC_RESEARCH", "evidence_refs": source.get("evidence_refs", [])}
        service.upsert_contact(contact, "synthetic")
        service.attach_hunter_result(new_id, hunter, "synthetic")
    elif case == "fixture_lifecycle":
        profile = service.v2.profile("synthetic")
        skills = list(dict.fromkeys(s for e in profile.get("evidence", []) if e.get("verified") for s in e.get("skills", [])))[:4]
        job = service.v2.import_job({"company_id": "referral-verification", "company": "Referral Verification Labs (synthetic)",
            "requisition_id": "REFERRAL-VERIFY-001", "title": "Backend Engineer (synthetic)", "location": "Remote, United States",
            "requirements": skills, "requirements_classified": True, "description": "SYNTHETIC lifecycle verification. Build dependable backend APIs with "+", ".join(skills)+". "*80,
            "active": True, "mode": "FIXTURE", "verification_status": "FIXTURE", "application_url": "https://example.test/referral-verification/backend",
            "deadline": (service.clock()+timedelta(days=14)).isoformat()})
        job_id = job["id"]
        service.v2.save_policy("referral-verification", {"status": "VERIFIED", "mode": "FIXTURE", "application_limit": None, "window_days": None,
            "reapply_days": None, "referral_before_apply": False, "source_url": "https://example.test/referral-verification/policy",
            "excerpt": "Synthetic policy fixture only, no restriction for this test employer.", "verified_at": service.now()})
        new_id = "referral-verification-contact"
        service.upsert_contact({"id": new_id, "name": "Taylor Synthetic", "role": "Backend Engineer", "company_id": "referral-verification",
            "employer_domain": "example.test", "current_employer_verified": True, "source_url": "https://example.test/referral-verification/team", "checked_at": service.now(),
            "relevance": "ENGINEERING", "relationship_class": "KNOWN_REFERRAL", "relationship_confirmed": True, "source": "USER_CONFIRMED",
            "evidence_refs": ["synthetic-fixture-relationship"]}, "synthetic")
    else: raise ValueError("Unknown labeled referral verification case")
    return service.create(job_id, "synthetic", new_id, wait_hours=48, synthetic=True, demo_wait_seconds=wait_seconds,
                          demo_followup_seconds=followup_seconds, hunter_lookup=False)
