"""Deterministic, bounded evidence ranking; no model or network access.

GraphMemory supplies candidate evidence, job and skill-path matches from its
actual relationship store. These helpers only normalize public job vocabulary
and order those graph results. Scores are relevance weights, not probabilities.
"""
from __future__ import annotations

import re


SELECTION_VERSION = "job-evidence-v1"
DEFAULT_EVIDENCE_LIMIT = 8
_ALIASES = {
    "postgres": "postgresql", "postgre sql": "postgresql", "postgresql": "postgresql",
    "rest api": "api", "rest apis": "api", "apis": "api", "api integrations": "api",
    "api integration": "api", "rest": "api", "restful": "api", "api": "api",
    "machine learning": "machine learning", "ml": "machine learning",
    "retrieval augmented generation": "rag", "retrieval-augmented generation": "rag",
    "large language models": "llm", "large language model": "llm", "llms": "llm",
    "golang": "go", "node.js": "nodejs", "node js": "nodejs",
    "javascript": "javascript", "js": "javascript", "typescript": "typescript",
    "c sharp": "c#", "c plus plus": "c++",
}
_STOP = set("a an and are as at be by for from has have in into is it of on or our that the their this to we will with you your engineering engineer software experience required preferred requirements qualifications years year team work working build built development develop using including strong skills ability knowledge role candidate candidates".split())


def skill_key(value):
    text = " ".join(str(value).casefold().strip().split())
    return _ALIASES.get(text, text)


def _text(value):
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        return " ".join(_text(x) for x in value)
    if isinstance(value, dict):
        return " ".join(_text(value.get(k, "")) for k in ("skill", "text", "description", "name"))
    return ""


def _contains(text, term):
    return bool(term and re.search(r"(?<![\w+#])" + re.escape(term) + r"(?![\w+#])", text, re.I))


def job_skill_matches(job, vocabulary):
    """Link only skills literally mentioned (or a fixed alias) in the full JD."""
    required = _text(job.get("requirements", [])).casefold()
    preferred = _text(job.get("preferred", [])).casefold()
    public = " ".join(_text(job.get(k, "")) for k in ("title", "description", "skills", "mentioned_skills")).casefold()
    result = {}
    for original in vocabulary:
        key = skill_key(original)
        aliases = {str(original).casefold(), key} | {a for a, b in _ALIASES.items() if b == key}
        if any(_contains(required, term) for term in aliases):
            result[key] = "required"
        elif any(_contains(preferred, term) for term in aliases):
            result[key] = "preferred"
        elif any(_contains(public, term) for term in aliases):
            result[key] = "mentioned"
    return result


def _terms(value):
    return {w for w in re.findall(r"[a-z][a-z0-9+#.-]{2,}", _text(value).casefold()) if w not in _STOP}


def select_graph_evidence(facts, job, skill_paths, *, limit=DEFAULT_EVIDENCE_LIMIT, provider="Neo4j Relate"):
    if type(limit) is not int or not 1 <= limit <= DEFAULT_EVIDENCE_LIMIT:
        raise ValueError("Evidence selection limit must be between one and eight")
    verified = {e["id"]: e for e in facts if e.get("verified") is True and str(e.get("claim", "")).strip()}
    vocabulary = [skill for e in verified.values() for skill in e.get("skills", [])]
    weights = job_skill_matches(job, vocabulary)
    job_terms = _terms([job.get("title", ""), job.get("requirements", []), job.get("preferred", []), job.get("description", "")])
    ranked = []
    for identity, fact in verified.items():
        matched = sorted(set(skill_paths.get(identity, [])) & set(weights))
        # Titles/claims are locally compared; they are never returned as reasons.
        terms = sorted(_terms([fact.get("title", ""), fact.get("claim", "")]) & job_terms)
        score = sum({"required": 12, "preferred": 8, "mentioned": 5}[weights[s]] for s in matched) + min(len(terms), 8)
        if not score:
            continue
        codes = ["JOB_SKILL_RELATIONSHIP"] if matched else []
        if terms:
            codes.append("PUBLIC_JOB_TERM_MATCH")
        ranked.append((score, identity, {"evidence_id": identity, "score": score, "reason_codes": codes,
                                       "matched_skills": matched, "matched_terms": terms[:8]}))
    ranked.sort(key=lambda row: (-row[0], row[1]))
    picked = ranked[:limit]
    # A degree is relevant to an explicit education requirement, never added
    # merely to pad the packet. An unclassified job can legitimately select none.
    evidence = [verified[identity] for _, identity, _ in picked]
    return {"evidence": evidence, "selection": {
        "algorithm": SELECTION_VERSION, "provider": provider, "job_id": job["id"],
        "selected_ids": [e["id"] for e in evidence], "selected_count": len(evidence),
        "verified_count": len(verified), "omitted_count": len(verified)-len(evidence),
        "limit": limit, "reasons": [reason for _, _, reason in picked],
        "empty_reason": None if evidence else "NO_VERIFIED_JOB_MATCH",
        "score_meaning": "Deterministic relevance weights, not a fit probability.",
    }}
