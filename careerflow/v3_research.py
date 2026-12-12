"""Local public research proposals and evidence-grounded, unsent outreach.

The importer reads one operator-configured artifact. It has no network client,
does not grant transmission consent, and never changes candidate relationships
or transactional application policies. Private drafts stay in V2 local storage.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import re
import threading
from urllib.parse import urlsplit

from .memory import GraphMemory
from .retrieval import _public_url
from .storage import digest
from .v2 import _redact
from .v2_discovery import company_key


DEFAULT_MANIFEST = Path(__file__).resolve().parents[1] / ".local/v3/research/policy-contact-manifest.json"
OFFICIAL_HOSTS = {"ramp": {"ramp.com", "www.ramp.com"},
                  "palantir": {"palantir.com", "www.palantir.com", "blog.palantir.com", "investors.palantir.com"}}
DRAFT_KINDS = {"linkedin", "recruiter_intro", "referral", "followup"}


def _text(value, limit=2000):
    if not isinstance(value, str) or len(value) > limit:
        raise ValueError("Invalid bounded public research text")
    return re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", value).strip()


def _official(value, company):
    url = _public_url(value)
    if urlsplit(url).hostname not in OFFICIAL_HOSTS.get(company, set()):
        raise ValueError("Research requires a configured official employer source")
    return url


def _contains_excerpt(text, excerpt):
    def normalize(value):
        visible = re.sub(r"\[([^\]]+)\]\([^\)]+\)", r"\1", value)
        return re.sub(r"\s+", " ", visible).strip().casefold()
    return bool(excerpt.strip()) and normalize(excerpt) in normalize(text)


def _nasiko(value):
    if value is None:
        return None
    if not isinstance(value, dict) or value.get("agent") != "careerflow-research" or value.get("model_calls") != 0:
        raise ValueError("Invalid public researcher provenance")
    for key, pattern in (("session_id", r"ses_[A-Za-z0-9_-]{1,100}"), ("trace_id", r"[0-9a-f]{32}"),
                         ("request_key", r"[0-9a-f]{64}")):
        if not re.fullmatch(pattern, str(value.get(key, ""))):
            raise ValueError("Incomplete public researcher provenance")
    return {key: value.get(key) for key in ("agent", "state", "model_calls", "version", "session_id", "trace_id", "request_key")}


class _PublicResearchGraph(GraphMemory):
    """An independent projection: researched professionals are never KNOWS edges."""
    @staticmethod
    def _projection(snapshot):
        nodes, edges = GraphMemory._projection(snapshot)
        for node in nodes.values():
            if node["label"] == "Candidate":
                node["label"] = "ResearchIndex"
        return nodes, [(a, "RESEARCHED" if relation == "KNOWS" else relation, b) for a, relation, b in edges]

    def public_contacts(self, company_id):
        with self._lock:
            if self.mode == "local":
                return [c for c in self._snapshot.get("contacts", []) if c["company_id"] == company_id]
            return self._read("MATCH (c:Contact)-[:WORKS_AT]->(:Company {key: $company}) RETURN c.payload AS payload",
                              {"company": "Company:" + company_id})


class V3ResearchService:
    def __init__(self, v2_service, manifest_path=None, *, memory_mode="relate"):
        self.v2, self.store = v2_service, v2_service.store
        # This is a constructor-only operator setting, never a request parameter.
        self.manifest_path = Path(manifest_path) if manifest_path else DEFAULT_MANIFEST
        self.memory_mode = memory_mode
        self._memory = None
        self._lock = threading.RLock()

    def close(self):
        with self._lock:
            if self._memory:
                self._memory.close()
                self._memory = None

    def _read_manifest(self):
        if self.manifest_path.stat().st_size > 1_000_000:
            raise ValueError("Public research manifest is too large")
        data = json.loads(self.manifest_path.read_text(encoding="utf-8"))
        if data.get("schema_version") != 1 or data.get("mode") != "LIVE_PUBLIC":
            raise ValueError("Expected a live public research manifest")
        if not isinstance(data.get("sources"), list) or not isinstance(data.get("policies"), list) or not isinstance(data.get("contacts"), list):
            raise ValueError("Incomplete public research manifest")
        if len(data["sources"]) > 20 or len(data["policies"]) > 10 or len(data["contacts"]) > 30:
            raise ValueError("Research import exceeds its bounded scope")
        sources = {}
        for source in data["sources"]:
            identity = _text(source.get("id"), 100)
            if not re.fullmatch(r"[a-z0-9_-]+", identity) or identity in sources:
                raise ValueError("Source identifiers must be unique")
            filename = source.get("content_artifact")
            if filename != identity + ".json":
                raise ValueError("Source artifacts must be adjacent named JSON files")
            path = self.manifest_path.parent / filename
            if path.is_symlink() or path.resolve().parent != self.manifest_path.parent.resolve() or path.stat().st_size > 5_000_000:
                raise ValueError("Invalid public source artifact")
            artifact = json.loads(path.read_text(encoding="utf-8"))
            documents = artifact.get("documents", [])
            if not documents or not isinstance(documents, list):
                raise ValueError("Full public source text is missing")
            text = "\n".join(d.get("markdown", "") for d in documents)
            if hashlib.sha256(text.encode()).hexdigest() != source.get("content_sha256") or not text.strip():
                raise ValueError("Public source content hash does not match")
            if documents[0].get("url") != source.get("source_url"):
                raise ValueError("Source artifact URL does not match")
            if source.get("provider") != artifact.get("provider") or _nasiko(source.get("nasiko")) != _nasiko(artifact.get("nasiko")):
                raise ValueError("Source provider provenance does not match its artifact")
            owner = next((cid for cid in OFFICIAL_HOSTS if urlsplit(source.get("source_url", "")).hostname in OFFICIAL_HOSTS[cid]), None)
            if owner is None:
                raise ValueError("Research source is not a configured official employer")
            sources[identity] = {"id": identity, "company_id": owner, "source_url": _official(source["source_url"], owner),
                                 "retrieved_at": _text(source.get("retrieved_at"), 80), "mode": "LIVE",
                                 "provider": _text(source.get("provider"), 80), "content_sha256": source["content_sha256"],
                                 "content_chars": len(text), "nasiko": _nasiko(source.get("nasiko")), "_text": text}
        return data, sources

    def import_manifest(self):
        """Import public proposals only; no candidate/policy approval side effects."""
        data, sources = self._read_manifest()
        companies = {}
        for raw in data["policies"]:
            cid = company_key(raw.get("company_id", ""))
            if cid not in OFFICIAL_HOSTS or cid in companies:
                raise ValueError("Unexpected or duplicate research company")
            if raw.get("status") != "UNKNOWN" or any(raw.get(key) is not None for key in ("application_limit", "window_days", "reapply_days", "referral_before_apply")):
                raise ValueError("Unreviewed research cannot establish enforceable restrictions")
            url = _official(raw.get("source_url"), cid)
            if not any(s["source_url"] == url and s["company_id"] == cid for s in sources.values()):
                raise ValueError("Policy source is not backed by imported full text")
            claims = []
            for claim in raw.get("policy_claims", []):
                if claim.get("type") != "INTERVIEW_PROCESS" or claim.get("status") != "OFFICIAL_SOURCE_VERIFIED":
                    raise ValueError("Only separate official general process claims are supported")
                claim_url = _official(claim.get("source_url"), cid)
                if not any(s["source_url"] == claim_url and s["company_id"] == cid for s in sources.values()):
                    raise ValueError("General process claim lacks its official source")
                if not any(s["source_url"] == claim_url and _contains_excerpt(s["_text"], claim.get("source_excerpt", "")) for s in sources.values()):
                    raise ValueError("General process excerpt is absent from its source")
                claims.append({"type": "INTERVIEW_PROCESS", "status": "OFFICIAL_SOURCE_REPORTED",
                               "claim": _text(claim.get("claim")), "source_url": claim_url,
                               "source_excerpt": _text(claim.get("source_excerpt")), "scope": _text(claim.get("scope", "")),
                               "verified_at": _text(claim.get("verified_at"), 80)})
            policy = {"id": "v3-public-policy-" + cid, "company_id": cid, "status": "UNKNOWN", "mode": "LIVE",
                      "application_limit": None, "window_days": None, "reapply_days": None, "referral_before_apply": None,
                      "source_url": url, "source_excerpt": _text(raw.get("source_excerpt", "")), "verified_at": None,
                      "researched_at": _text(raw.get("researched_at", data.get("captured_at")), 80),
                      "review_required": True, "unknown_does_not_mean_unrestricted": True}
            companies[cid] = {"company_id": cid, "policy": policy, "general_process": claims, "contacts": [],
                              "sources": [{k: v for k, v in s.items() if k != "_text"} for s in sources.values() if s["company_id"] == cid], "captured_at": data.get("captured_at")}
        seen = set()
        for raw in data["contacts"]:
            cid, identity = company_key(raw.get("company_id", "")), _text(raw.get("id"), 120)
            if cid not in companies or identity in seen or not re.fullmatch(r"[a-z0-9_-]+", identity):
                raise ValueError("Invalid public contact proposal")
            seen.add(identity)
            url = _official(raw.get("source_url"), cid)
            if not any(s["source_url"] == url and s["company_id"] == cid for s in sources.values()):
                raise ValueError("Contact source is not backed by imported full text")
            name = _text(raw.get("name"), 150)
            excerpt = _text(raw.get("source_excerpt", ""))
            if not any(s["source_url"] == url and _contains_excerpt(s["_text"], name) and _contains_excerpt(s["_text"], excerpt) for s in sources.values()):
                raise ValueError("Public professional identity or excerpt is absent from its source")
            # Public role verification is deliberately distinct from a known
            # relationship, deliverable address, or confirmed recruiting remit.
            role = _text(raw.get("role"), 150)
            relevance = "LOW" if re.search(r"chief executive|\bceo\b|co-ceo", role, re.I) else "COMPANY_ENGINEERING" if re.search(r"technology|engineer|\bcto\b", role, re.I) else "REQUIRES_REVIEW"
            role_terms = {"Chief Technology Officer": ("cto", "chief technology officer"),
                          "Chief Executive Officer": ("ceo", "chief executive officer")}.get(role, (role,))
            if not any(re.search(r"(?<!\w)" + re.escape(term) + r"(?!\w)", excerpt, re.I) for term in role_terms):
                raise ValueError("Public professional role is not supported by its excerpt")
            contact = {"id": identity, "company_id": cid, "name": name, "role": role,
                       "source_url": url, "source_excerpt": excerpt,
                       "source_role_verified": True, "verified": False, "relationship_verified": False,
                       "relationship": "PUBLIC_PROFESSIONAL_NO_PRIOR_RELATIONSHIP", "recipient_verified": False,
                       "email": None, "contact_channel": None, "hiring_manager_verified": False,
                       "relevance": relevance, "relevance_note": _text(raw.get("relevance", "")),
                       "role_source_date": raw.get("role_source_date"), "observed_at": _text(raw.get("verified_at"), 80),
                       "provenance": "LIVE_PUBLIC_OFFICIAL", "status": "PROPOSED", "confirmation_required": True}
            companies[cid]["contacts"].append(contact)
        import_hash = digest(companies)
        with self._lock, self.store.transaction() as db:
            for cid, context in companies.items():
                context["import_hash"] = import_hash
                self.store.put(db, "v3_research_company", cid, context)
            result = {"id": import_hash, "company_ids": sorted(companies), "company_count": len(companies),
                      "contact_proposals": len(seen), "general_process_claims": sum(len(c["general_process"]) for c in companies.values()),
                      "nasiko_sessions": sorted({s["nasiko"]["session_id"] for s in sources.values() if s["nasiko"]}),
                      "imported_at": self.v2.now(), "policy_approvals": 0, "known_relationships_added": 0, "network_calls": 0}
            self.store.put(db, "v3_research_import", import_hash, result)
        return result

    def _graph(self):
        with self.store.connect() as db:
            contexts = self.store.all(db, "v3_research_company")
        if self._memory is None:
            self._memory = _PublicResearchGraph(self.v2.data_dir / "v3-public-research.rl", mode=self.memory_mode)
        self._memory.sync_snapshot({"candidate": {"id": "public-research-index", "kind": "PUBLIC_INDEX"},
                                    "policies": [c["policy"] for c in contexts],
                                    "contacts": [p for c in contexts for p in c["contacts"]]})
        return self._memory

    def company_context(self, company_id):
        cid = company_key(company_id)
        with self._lock, self.store.connect() as db:
            context = self.store.get(db, "v3_research_company", cid)
            if context is None:
                return {"company_id": cid, "status": "NOT_RESEARCHED", "policy": {"status": "UNKNOWN"}, "contacts": [], "sources": [], "general_process": []}
            graph = self._graph()
            return {**context, "status": "RESEARCH_IMPORTED", "policy": graph.policy_for_company(cid),
                    "contacts": graph.public_contacts(cid),
                    "memory": {"provider": "Neo4j Relate" if graph.mode == "relate" else "json", "stats": graph.stats(),
                               "relationship_semantics": "RESEARCHED professional, not a candidate KNOWS relationship"}}

    def contact_proposals(self, company_id):
        return self.company_context(company_id)["contacts"]

    def draft(self, job_id, profile_id="private", kind="linkedin", contact_id=None):
        if kind not in DRAFT_KINDS:
            raise ValueError("Unsupported local outreach draft kind")
        with self._lock, self.v2._lock:
            profile, job = self.v2.profile(profile_id), self.v2.job(job_id)
            context = self.company_context(job["company_id"])
            contact = next((c for c in context["contacts"] if c["id"] == contact_id), None)
            if contact_id and contact is None:
                raise ValueError("Contact proposal does not belong to this company")
            selection = self.v2._select_evidence(profile, job)
            expected = {e["id"]: e for e in profile.get("evidence", []) if e.get("verified") is True}
            facts = selection["evidence"][:2]
            if any(expected.get(f.get("id")) != f for f in facts):
                raise ValueError("Draft evidence must match verified source facts")
            # Rendering remains local. Redact contact data/raw source syntax even
            # though these drafts are never submitted to a model or mail service.
            claims = [{"evidence_id": f["id"], "text": _redact(f["claim"], profile)} for f in facts]
            named = contact is not None and contact["relevance"] != "LOW"
            greeting = "Hi " + contact["name"].split()[0] + "," if named else "Hello,"
            title, company = job["title"], job["company"]
            opening = f"I'm interested in the {title} role at {company}."
            text, status, missing = "", "DRAFT", []
            application = next((r for r in self.v2.runs() if r.get("profile_id") == profile_id and r.get("job_id") == job_id and r.get("applied_at") and r.get("submission_method") == "MANUAL"), None)
            if not claims:
                status, missing = "NEEDS_INPUT", ["NO_VERIFIED_JOB_RELEVANT_EVIDENCE"]
            elif kind == "followup" and application is None:
                status, missing = "NEEDS_INPUT", ["CONFIRMED_MANUAL_APPLICATION_REQUIRED"]
            elif kind == "followup" and (application.get("response_received") or application.get("followup_status") == "CANCELLED" or application.get("status") in {"REJECTED", "OFFER", "CLOSED"}):
                status, missing = "NEEDS_INPUT", ["FOLLOWUP_SUPERSEDED_BY_RESPONSE_OR_CLOSURE"]
            elif kind == "linkedin":
                skills = list(dict.fromkeys(_redact(s, profile) for fact in facts for s in fact.get("skills", [])))[:2]
                background = "My background includes " + ", ".join(skills) + "." if skills else ""
                text = f"{greeting} {opening} {background} I'd appreciate connecting and learning about the team."
                if len(text) > 300:
                    text = f"{greeting} I'm interested in engineering opportunities at {company}. {background} I'd appreciate connecting and learning about the team."
                if len(text) > 300:
                    text = f"{greeting} I'm interested in engineering opportunities at {company}. I'd appreciate connecting and learning about the team."
            else:
                body = "\n".join("- " + c["text"] for c in claims)
                if kind == "referral":
                    ask = "If the role fits what your team needs, would you be comfortable advising whether a referral is appropriate? I understand if you are not the right person to ask."
                elif kind == "followup":
                    opening = f"I'm following up on my application for the {title} role at {company}."
                    ask = "I remain interested and would appreciate any update on the process or the appropriate next step."
                else:
                    ask = "Are you the right person to discuss this opening, or could you point me toward the relevant recruiting team?"
                text = f"{greeting}\n\n{opening}\n\nRelevant background:\n{body}\n\n{ask}"
            value = {"job_id": job_id, "profile_id": profile_id, "profile_version": profile.get("version"),
                     "profile_content_hash": profile.get("content_hash"),
                     "job_version": job.get("version"), "job_content_hash": job.get("content_hash"), "kind": kind,
                     "contact_proposal_id": contact_id, "recipient_name": contact["name"] if named else None,
                     "recipient_email": None, "recipient_verified": False, "addressing": "PUBLIC_NAME_ONLY" if named else "UNADDRESSED",
                     "confirmation_required": True, "relationship_assumed": False, "status": status, "send_status": "UNSENT",
                     "text": text, "character_count": len(text), "channel_limit": 300 if kind == "linkedin" else None,
                     "evidence_claims": claims, "selection": selection["selection"], "missing_inputs": missing,
                     "application_reference": application["id"] if application and kind == "followup" else None,
                     "research_sources": context.get("sources", []), "policy_status": context["policy"]["status"],
                     "generation": "LOCAL_VERIFIED_EVIDENCE", "model_calls": 0, "external_transmission": False,
                     "privacy_classification": "PRIVATE" if profile.get("kind") == "private" else "SYNTHETIC"}
            value["id"] = "v3-outreach-" + digest(value)[:28]
            with self.store.transaction() as db:
                old = self.store.get(db, "v3_outreach_draft", value["id"])
                value["created_at"] = old.get("created_at") if old else self.v2.now()
                self.store.put(db, "v3_outreach_draft", value["id"], value)
            return value

    def drafts(self, job_id, profile_id="private"):
        profile, job = self.v2.profile(profile_id), self.v2.job(job_id)
        with self.store.connect() as db:
            return [{**d, "stale": d.get("profile_content_hash") != profile.get("content_hash") or d.get("job_content_hash") != job.get("content_hash")}
                    for d in self.store.all(db, "v3_outreach_draft") if d["job_id"] == job_id and d["profile_id"] == profile_id]
