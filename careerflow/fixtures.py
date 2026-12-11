"""Synthetic demo data. No real candidate, contact or job opening is represented."""
from datetime import timedelta


def build_fixtures(now):
    evidence = [
        {"id": "exp-api", "kind": "Experience", "title": "Backend Engineer", "organization": "Demo Systems",
         "period": "2022–2026", "claim": "Built Python APIs and PostgreSQL services with automated tests and reliable third-party API integrations.",
         "skills": ["Python", "REST APIs", "PostgreSQL", "Testing", "API integrations"], "verified": True, "source": "synthetic fixture"},
        {"id": "proj-rag", "kind": "Project", "title": "Support Knowledge Assistant", "organization": "Personal project",
         "period": "2025", "claim": "Implemented a retrieval-augmented generation assistant with document ingestion, embeddings, and source-linked answers.",
         "skills": ["Python", "RAG", "Embeddings", "LLM", "Evaluation"], "verified": True, "source": "synthetic fixture"},
        {"id": "proj-agents", "kind": "Project", "title": "Durable Research Agent", "organization": "Personal project",
         "period": "2026", "claim": "Developed a LangGraph agent with tool integrations, idempotent operations, and persisted workflow checkpoints.",
         "skills": ["Python", "LangGraph", "Agents", "API integrations", "Distributed systems"], "verified": True, "source": "synthetic fixture"},
        {"id": "edu-cs", "kind": "Education", "title": "BS Computer Science", "organization": "Example University",
         "period": "2018–2022", "claim": "Completed a BS in Computer Science, including algorithms, databases, and machine learning coursework.",
         "skills": ["Algorithms", "Databases", "Machine learning"], "verified": True, "source": "synthetic fixture"},
    ]
    contacts = [
        {"id": "contact-relay", "name": "Morgan Demo", "company_id": "relay", "role": "Software Engineer",
         "email": "morgan@example.test", "relationship": "Former project collaborator (synthetic)", "provenance": "FIXTURE", "verified": True},
        {"id": "contact-seedling", "name": "Taylor Demo", "company_id": "seedling", "role": "Hiring manager",
         "email": "taylor@example.test", "relationship": "User-provided hiring contact (synthetic)", "provenance": "FIXTURE", "verified": True},
    ]
    profile = {"id": "demo-candidate", "name": "Alex Demo", "email": "alex@example.test", "mode": "FIXTURE",
               "seniority": "mid", "years_experience": 4, "skills": sorted({s for e in evidence for s in e["skills"]}),
               "evidence": evidence, "education": [evidence[3]], "employment_history": [evidence[0]],
               "projects": evidence[1:3], "master_resume": "# Alex Demo\n\n" + "\n\n".join(e["claim"] for e in evidence),
               "preferences": {"roles": ["Backend Engineer", "Applied AI Engineer"], "industries": ["Software", "AI"],
                               "locations": ["Remote", "San Francisco"], "relocation": False,
                               "referral_wait_hours": 48, "followup_days": 5},
               "history_complete": True, "contacts": contacts,
               "existing_applications": [
                   {"id": "prior-google-one", "company_id": "google", "requisition_id": "DEMO-OLD-1",
                    "applied_at": (now - timedelta(days=7)).isoformat(), "status": "APPLIED", "mode": "FIXTURE"},
                   {"id": "prior-google-two", "company_id": "google", "requisition_id": "DEMO-OLD-2",
                    "applied_at": (now - timedelta(days=15)).isoformat(), "status": "REJECTED", "mode": "FIXTURE"},
               ]}
    base = {"status": "VERIFIED", "mode": "FIXTURE", "application_limit": None, "window_days": None,
            "reapply_days": None, "referral_before_apply": None, "verified_at": "2026-12-11T20:00:00+00:00",
            "confidence": "high", "source_url": "https://example.test/hiring-policy",
            "excerpt": "Synthetic company policy for the sandbox: no application quota is imposed in this fixture."}
    policies = [
        {**base, "id": "policy-google", "company_id": "google", "application_limit": 3, "window_days": 30, "reapply_days": 90,
         "source_url": "https://support.google.com/googlecareers/answer/6095391",
         "excerpt": "Dated policy fixture: at most three applications in a rolling 30-day window; wait 90 days before reapplying to the same job.",
         "notes": "Rules checked against official help on 2026-12-11. These opportunities and history are synthetic, not live Google openings."},
        {**base, "id": "policy-relay", "company_id": "relay", "referral_before_apply": False},
        {**base, "id": "policy-seedling", "company_id": "seedling", "referral_before_apply": False},
        {**base, "id": "policy-unknown", "company_id": "unknown", "status": "UNKNOWN", "confidence": "unknown", "source_url": None,
         "verified_at": None, "excerpt": "No official hiring-policy evidence is available. Unknown does not mean unrestricted."},
    ]
    def job(identity, company_id, company, title, reqs, preferred, seniority="mid", deadline_days=14, **extra):
        return {"id": identity, "company_id": company_id, "company": company, "title": title,
                "requisition_id": "DEMO-" + identity.upper(), "location": "Remote", "seniority": seniority,
                "requirements": reqs, "preferred": preferred, "mode": "FIXTURE", "active": True,
                "posted_at": (now - timedelta(days=2)).isoformat(), "deadline": (now + timedelta(days=deadline_days)).isoformat(),
                "application_url": "https://example.test/jobs/" + identity,
                "description": f"SYNTHETIC DEMO OPENING — {title}, {company}.\n\nOur engineering team builds dependable software for customers. "
                    f"You will design APIs, collaborate with product teams, review code, and improve production reliability. "
                    f"Required qualifications: {', '.join(reqs)}. Preferred qualifications: {', '.join(preferred)}. "
                    "The position is full time and remote. This fixture is not a real opening and cannot receive real applications.", **extra}
    jobs = [
        job("google-backend", "google", "Google (demo roles)", "Backend Software Engineer", ["Python", "REST APIs", "PostgreSQL", "Testing"], ["Distributed systems", "API integrations"]),
        job("google-ml", "google", "Google (demo roles)", "Applied ML Engineer", ["Python", "Machine learning", "TensorFlow", "Model deployment"], ["RAG", "Evaluation"]),
        job("google-platform", "google", "Google (demo roles)", "Senior Platform Engineer", ["Python", "Kubernetes", "Go", "Distributed systems"], ["Testing"], seniority="senior"),
        job("relay-backend", "relay", "Relay Labs (synthetic)", "Agent Platform Engineer", ["Python", "LangGraph", "Agents", "API integrations"], ["RAG", "Testing"]),
        job("seedling-api", "seedling", "Seedling AI (synthetic)", "Backend / Applied AI Engineer", ["Python", "REST APIs", "RAG"], ["LangGraph", "Embeddings"], company_type="startup"),
        job("unknown-role", "unknown", "Unknown Policy Co (synthetic)", "Backend Engineer", ["Python", "REST APIs"], ["PostgreSQL"]),
    ]
    return {"candidate": profile, "jobs": jobs, "policies": policies, "contacts": contacts}
