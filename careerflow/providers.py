"""Explicit read-only discovery/research providers; no application POST exists here."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import hashlib
from html import unescape
from html.parser import HTMLParser
import json
from pathlib import Path
import re
import tempfile
from typing import Any

import httpx


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class _TextExtractor(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts, self.hidden = [], 0

    def handle_starttag(self, tag, attrs):
        if tag in {"script", "style", "noscript"}:
            self.hidden += 1
        elif tag in {"p", "li", "h1", "h2", "h3", "h4", "br", "div"}:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in {"script", "style", "noscript"}:
            self.hidden = max(0, self.hidden - 1)
        elif tag in {"p", "li", "h1", "h2", "h3", "h4", "div"}:
            self.parts.append("\n")

    def handle_data(self, data):
        if not self.hidden:
            self.parts.append(data)


def html_text(value: str) -> str:
    parser = _TextExtractor()
    # Greenhouse encodes its HTML once or twice, as documented by its API.
    parser.feed(unescape(unescape(value)))
    lines = [re.sub(r"[ \t]+", " ", line).strip() for line in "".join(parser.parts).splitlines()]
    return "\n".join(line for line in lines if line)


_SKILLS = {
    "Python": r"\bpython\b", "Java": r"\bjava\b", "JavaScript": r"\bjavascript\b",
    "TypeScript": r"\btypescript\b", "Go": r"\bgolang\b|\bgo programming\b",
    "SQL": r"\bsql\b", "PostgreSQL": r"\bpostgres(?:ql)?\b", "AWS": r"\baws\b|amazon web services",
    "Docker": r"\bdocker\b", "Kubernetes": r"\bkubernetes\b", "APIs": r"\bapis?\b|\brest(?:ful)?\b",
    "Machine Learning": r"\bmachine learning\b", "RAG": r"\brag\b|retrieval.augmented generation",
    "LangGraph": r"\blanggraph\b", "React": r"\breact\b", "Distributed Systems": r"distributed systems",
}


def mentioned_skills(text: str) -> list[str]:
    return [skill for skill, pattern in _SKILLS.items() if re.search(pattern, text, re.I)]


def qualifications(text: str) -> tuple[list[str], list[str], bool]:
    """Conservative, explainable extraction. Unclassified mentions stay unclassified."""
    required, preferred, section = [], [], None
    for line in text.splitlines():
        heading = line.strip().casefold().rstrip(":")
        if len(heading) < 100 and re.search(r"^(minimum qualifications|required qualifications|requirements|what you bring|what you.ll bring|you have|qualifications)$", heading):
            section = required
            continue
        if len(heading) < 100 and re.search(r"^(preferred qualifications|nice to have|bonus points|preferred skills)$", heading):
            section = preferred
            continue
        if len(heading) < 70 and re.search(r"^(benefits|about us|about the role|responsibilities|what you.ll do|compensation|salary|our team)$", heading):
            section = None
        if section is not None:
            section.append(line)
    return mentioned_skills("\n".join(required)), mentioned_skills("\n".join(preferred)), bool(required)


class GreenhouseProvider:
    """Public GET job-board API only. Unknown values remain null; errors propagate."""
    BASE_URL = "https://boards-api.greenhouse.io/v1/boards"

    def __init__(self, client: httpx.Client | None = None, limit: int = 50):
        self.client = client
        self.limit = max(1, min(limit, 100))

    def discover(self, board_token: str, preferences: dict | None = None) -> list[dict]:
        if not re.fullmatch(r"[a-zA-Z0-9_-]{1,80}", board_token):
            raise ValueError("Use the employer's Greenhouse board token, not a URL")
        client = self.client or httpx.Client(timeout=20, follow_redirects=False)
        try:
            response = client.get(f"{self.BASE_URL}/{board_token}/jobs", params={"content": "true"})
            response.raise_for_status()
            records = response.json().get("jobs")
            if not isinstance(records, list):
                raise ValueError("Greenhouse returned no jobs list")
            # Rank results before truncation, but do not claim semantic/LLM matching.
            roles = (preferences or {}).get("roles", [])
            role_words = {w.casefold() for role in roles for w in re.findall(r"[A-Za-z]+", role)}
            if role_words:
                records.sort(key=lambda j: -len(role_words & set(re.findall(r"[a-z]+", j.get("title", "").casefold()))))
            jobs = []
            seen = set()
            for record in records[:self.limit]:
                post_id = record.get("id")
                if not isinstance(post_id, (str, int)) or not str(post_id).isdigit():
                    continue
                # The list's content=true normally provides the full description.
                if not record.get("content"):
                    detail = client.get(f"{self.BASE_URL}/{board_token}/jobs/{post_id}")
                    detail.raise_for_status()
                    record = {**record, **detail.json()}
                description = html_text(record.get("content", ""))
                if not description:
                    continue
                requisition = str(record.get("requisition_id") or record.get("internal_job_id") or post_id)
                key = (board_token.casefold(), requisition)
                if key in seen:
                    continue
                seen.add(key)
                required, preferred, classified = qualifications(description)
                title = record.get("title", "Untitled role")
                seniority = "senior" if re.search(r"\b(senior|staff|principal|lead)\b", title, re.I) else "junior" if re.search(r"\b(junior|intern|graduate|entry)\b", title, re.I) else "unknown"
                url = record.get("absolute_url")
                if not isinstance(url, str) or not url.startswith("https://"):
                    url = f"https://job-boards.greenhouse.io/{board_token}/jobs/{post_id}"
                jobs.append({
                    "id": f"greenhouse-{board_token.casefold()}-{requisition}",
                    "company_id": board_token.casefold(), "company": record.get("company_name") or board_token,
                    "title": title, "requisition_id": requisition, "source_post_id": str(post_id),
                    "location": (record.get("location") or {}).get("name") or "Unknown",
                    "description": description, "requirements": required, "preferred": preferred,
                    "mentioned_skills": mentioned_skills(description), "seniority": seniority,
                    "requirements_classified": classified, "qualification_extraction": "HEURISTIC",
                    "application_url": url, "deadline": record.get("application_deadline"),
                    "posted_at": record.get("first_published"), "updated_at": record.get("updated_at"),
                    "mode": "LIVE", "provider": "greenhouse", "retrieved_at": utc_now().isoformat(),
                    "source_url": f"{self.BASE_URL}/{board_token}/jobs/{post_id}",
                })
            return jobs
        finally:
            if self.client is None:
                client.close()


class PolicyResearch:
    GOOGLE_URL = "https://support.google.com/googlecareers/answer/6095391?hl=en"

    def __init__(self, data_dir: str | Path, client: httpx.Client | None = None, cache_hours: int = 24):
        self.directory = Path(data_dir) / "policy-cache"
        self.directory.mkdir(parents=True, exist_ok=True)
        self.client, self.cache_hours = client, cache_hours

    @staticmethod
    def unknown(company: str, mode: str, reason: str) -> dict:
        return {"id": f"policy-{company}", "company_id": company, "status": "UNKNOWN", "mode": mode,
                "application_limit": None, "window_days": None, "reapply_days": None,
                "referral_before_apply": None, "source_url": None, "excerpt": "",
                "verified_at": None, "checked_at": utc_now().isoformat(), "confidence": "unknown", "reason": reason}

    def research(self, company: str, mode: str = "fixture", force: bool = False) -> dict:
        if mode not in {"fixture", "live"}:
            raise ValueError("Research mode must be fixture or live")
        company = str(company).strip().casefold()
        if not company:
            raise ValueError("Company is required")
        key = hashlib.sha256(f"{company}:{mode}".encode()).hexdigest()[:24]
        path = self.directory / f"{key}.json"
        if not force and path.exists():
            try:
                cached = json.loads(path.read_text(encoding="utf-8"))
                if datetime.fromisoformat(cached["checked_at"]) > utc_now() - timedelta(hours=self.cache_hours):
                    return {**cached, "cached": True}
            except (ValueError, KeyError, TypeError):
                pass
        result = self.unknown(company, mode.upper(), "No reviewed official hiring-policy source is configured for this company.")
        if company == "google":
            result["source_url"] = self.GOOGLE_URL
            if mode == "fixture":
                result.update(self._verified("FIXTURE", "2026-12-11T00:00:00+00:00"))
                result["reason"] = "Dated policy fixture; this request did not verify the live source."
            else:
                client = self.client or httpx.Client(timeout=20, follow_redirects=False)
                try:
                    response = client.get(self.GOOGLE_URL)
                    response.raise_for_status()
                    text = re.sub(r"\s+", " ", html_text(response.text)).casefold()
                    limit_ok = re.search(r"apply to up to three jobs within a rolling 30 day window", text)
                    cooldown_ok = re.search(r"wait 90 days before re[\- ]applying for the same job", text)
                    if limit_ok and cooldown_ok:
                        result.update(self._verified("LIVE", utc_now().isoformat()))
                        result["reason"] = "Both numeric rules were found on the configured official source. Referral ordering remains unknown."
                    else:
                        result["reason"] = "Official source was retrieved, but expected rule text could not be verified; manual review required."
                except (httpx.HTTPError, ValueError) as exc:
                    result["reason"] = f"Official source could not be verified ({type(exc).__name__}); no restriction values assumed."
                finally:
                    if self.client is None:
                        client.close()
        result["checked_at"] = utc_now().isoformat()
        result["cached"] = False
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=self.directory, suffix=".tmp", delete=False) as handle:
            handle.write(json.dumps(result))
            temporary = Path(handle.name)
        temporary.replace(path)
        return result

    def _verified(self, mode: str, verified_at: str) -> dict:
        return {"status": "VERIFIED", "mode": mode, "application_limit": 3, "window_days": 30,
                "reapply_days": 90, "referral_before_apply": None, "verified_at": verified_at,
                "confidence": "high", "excerpt": "three jobs within a rolling 30 day window; wait 90 days before re-applying for the same job"}
