"""Bounded public-employer discovery beside the existing official ATS adapters.

Only fixed public role queries leave this module. Per-company persistent
reservations cap direct Firecrawl at one search and two scrapes per 24-hour
window. An uncertain attempt is never automatically repeated. Markdown alone
does not establish an open vacancy, including when a fetch succeeds.
"""
from __future__ import annotations

import asyncio
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser
import hashlib
import json
from pathlib import Path
import re
import sqlite3
from urllib.parse import urljoin, urlsplit
from uuid import uuid4

from .providers import html_text
from .retrieval import RetrievalError, _public_url
from .v2_discovery import ats_identity, canonical_url, company_key, deduplicate, normalize_job


UTC = timezone.utc
CAPS = {"search": 1, "scrape": 2}
ROLE = re.compile(r"engineer|developer|machine.learning|applied.ai|forward.deployed", re.I)
CLOSED = re.compile(r"no longer (?:accepting applications|available)|position (?:has been |is )filled|job (?:has )?closed", re.I)
RESTRICTED = re.compile(r"captcha|verify (?:that )?you are human|access denied|sign in to (?:view|continue)|log in to (?:view|continue)", re.I)


class SourceError(ValueError):
    def __init__(self, code):
        self.code = code
        super().__init__(code)


def _date(value):
    try:
        result = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return result.replace(tzinfo=UTC) if result.tzinfo is None else result.astimezone(UTC)
    except ValueError:
        return None


def _official_url(url, company):
    try:
        url = canonical_url(_public_url(url))
    except (ValueError, RetrievalError, TypeError):
        raise SourceError("INVALID_PUBLIC_EMPLOYER_URL") from None
    host = (urlsplit(url).hostname or "").removeprefix("www.")
    configured = (urlsplit(company["careers_url"]).hostname or "").removeprefix("www.")
    if host != configured:
        raise SourceError("UNCONFIGURED_EMPLOYER_DOMAIN")
    return url


class _Page(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.scripts, self.links = [], []
        self._script, self._link = None, None

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "script" and attrs.get("type", "").casefold() == "application/ld+json":
            self._script = []
        if tag == "a" and attrs.get("href"):
            self._link = [attrs["href"], []]

    def handle_data(self, value):
        if self._script is not None:
            self._script.append(value)
        if self._link is not None:
            self._link[1].append(value)

    def handle_endtag(self, tag):
        if tag == "script" and self._script is not None:
            self.scripts.append("".join(self._script))
            self._script = None
        if tag == "a" and self._link is not None:
            self.links.append((self._link[0], "".join(self._link[1])))
            self._link = None


def _job_postings(value):
    if isinstance(value, list):
        return [j for row in value for j in _job_postings(row)]
    if not isinstance(value, dict):
        return []
    kind = value.get("@type")
    result = [value] if kind == "JobPosting" or isinstance(kind, list) and "JobPosting" in kind else []
    return result + _job_postings(value.get("@graph", []))


def _structured(document, company, now):
    """Return a single independently inspectable employer JobPosting proof."""
    source = _official_url(document.get("url", ""), company)
    html = document.get("html")
    if not isinstance(html, str) or len(html) > 500_000:
        return None, "STRUCTURED_AVAILABILITY_EVIDENCE_UNAVAILABLE"
    metadata = document.get("metadata") or {}
    status = document.get("http_status", metadata.get("statusCode"))
    if type(status) is not int or status != 200:
        return None, "HTTP_AVAILABILITY_UNCONFIRMED"
    if CLOSED.search(html_text(html)):
        return None, "SOURCE_EXPLICITLY_CLOSED"
    if RESTRICTED.search(html_text(html)):
        return None, "ACCESS_RESTRICTED"
    page = _Page()
    page.feed(html)
    records = []
    for script in page.scripts[:20]:
        try:
            records.extend(_job_postings(json.loads(script)))
        except (ValueError, RecursionError):
            continue
    matching = []
    for record in records:
        try:
            url = _official_url(record.get("url", ""), company)
        except (ValueError, RetrievalError):
            continue
        org = record.get("hiringOrganization")
        if url != source or not isinstance(org, dict) or company_key(org.get("name", "")) != company_key(company["name"]):
            continue
        if not isinstance(record.get("title"), str) or not isinstance(record.get("description"), str) or len(html_text(record["description"])) < 300:
            continue
        deadline, published = _date(record.get("validThrough")), _date(record.get("datePosted"))
        if not deadline or deadline <= now or not published or published > now + timedelta(minutes=5):
            continue
        apply_links = []
        for href, label in page.links:
            if not re.search(r"\bapply\b|submit application", label, re.I):
                continue
            try:
                apply = _official_url(urljoin(source, href), company)
                # A generic site-wide "apply" link is not proof this specific
                # requisition currently accepts applications.
                if urlsplit(apply).path.startswith(urlsplit(source).path.rstrip("/") + "/"):
                    apply_links.append(apply)
            except (ValueError, RetrievalError):
                continue
        if apply_links:
            matching.append((record, apply_links[0]))
    if len(matching) != 1:
        return None, "JOBPOSTING_OR_CURRENT_APPLICATION_UNCONFIRMED"
    record, apply_url = matching[0]
    return {"job_posting": record, "apply_url": apply_url, "source_url": source, "http_status": status,
            "html": html, "html_sha256": hashlib.sha256(html.encode()).hexdigest()}, None


def trusted_employer_page(job, company, now=None):
    """Require the configured company, full structured source and fresh proof.

    The ordinary RetrievalClient currently returns markdown only. Such records
    intentionally fail this predicate; no synthetic metadata fills that gap.
    """
    now = now or datetime.now(UTC)
    proof = job.get("employer_page_evidence")
    if not isinstance(proof, dict) or job.get("provider") != "employer_public" or job.get("mode") != "LIVE":
        return False
    if job.get("verification_status") != "OPEN_VERIFIED" or job.get("open_verified") is not True or company_key(job.get("company_id", "")) != company_key(company["id"]):
        return False
    when = _date(job.get("retrieved_at"))
    if when is None or not now - timedelta(days=2) <= when <= now + timedelta(minutes=5):
        return False
    try:
        parsed, error = _structured({"url": proof.get("source_url"), "html": proof.get("html"), "http_status": proof.get("http_status")}, company, now)
        return (error is None and parsed["html_sha256"] == proof.get("html_sha256")
                and canonical_url(job.get("source_url")) == parsed["source_url"]
                and canonical_url(job.get("application_url")) == parsed["source_url"]
                and job.get("title") == parsed["job_posting"]["title"]
                and job.get("description") == html_text(parsed["job_posting"]["description"]))
    except (ValueError, RetrievalError, KeyError, TypeError):
        return False


class V3Sources:
    def __init__(self, v2_discovery, data_dir, retrieval=None, *, clock=None):
        self.base, self.retrieval = v2_discovery, retrieval
        self.clock = clock or (lambda: datetime.now(UTC))
        self.path = Path(data_dir) / "v3-public-sources.sqlite3"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._db() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS windows(company_id TEXT PRIMARY KEY,id TEXT,created_at TEXT,result TEXT);
                CREATE TABLE IF NOT EXISTS operations(id TEXT PRIMARY KEY,company_id TEXT,window_id TEXT,
                    operation TEXT,state TEXT,result TEXT,error_code TEXT,created_at TEXT);
            """)

    @contextmanager
    def _db(self):
        db = sqlite3.connect(self.path, timeout=30)
        db.row_factory = sqlite3.Row
        try:
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    def watchlist(self, include_demo=False):
        return [{**c, "v3_source_capability": "OFFICIAL_ATS" if c.get("ats") else "BOUNDED_PUBLIC_EMPLOYER_RESEARCH"}
                for c in self.base.watchlist(include_demo)]

    def _company(self, company_id):
        company = next((c for c in self.watchlist(True) if c["id"] == company_key(company_id)), None)
        if company is None:
            raise SourceError("COMPANY_NOT_CONFIGURED")
        _official_url(company["careers_url"], company)
        return company

    def _ats_jobs(self, company, *args, **kwargs):
        if company.get("ats") not in {"greenhouse", "ashby", "lever", "lever-eu"}:
            raise SourceError("OFFICIAL_ATS_NOT_CONFIGURED")
        window = self._window(company["id"])
        prior = json.loads(window["result"]) if window["result"] else {}
        result = {"company_id": company["id"], "jobs": [], "official_ats_adapter_invocations": prior.get("official_ats_adapter_invocations", 0) + 1}
        try:
            result.update(jobs=self.base._ats_jobs(company, *args, **kwargs), status="OFFICIAL_ATS_COMPLETE")
        except Exception:
            result.update(status="BLOCKED", errors=["OFFICIAL_ATS_RETRIEVAL_FAILED"])
            with self._db() as db:
                db.execute("UPDATE windows SET result=? WHERE company_id=? AND id=?", (json.dumps(result), company["id"], window["id"]))
            raise
        with self._db() as db:
            db.execute("UPDATE windows SET result=? WHERE company_id=? AND id=?", (json.dumps(result), company["id"], window["id"]))
        return result["jobs"]

    def trusted_employer_page(self, job, now=None):
        try:
            return trusted_employer_page(job, self._company(job.get("company_id")), now or self.clock())
        except (ValueError, TypeError):
            return False

    def _window(self, company_id):
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            current = db.execute("SELECT * FROM windows WHERE company_id=?", (company_id,)).fetchone()
            if current and _date(current["created_at"]) > self.clock() - timedelta(hours=24):
                return dict(current)
            unresolved = db.execute("SELECT 1 FROM operations WHERE company_id=? AND state IN ('IN_FLIGHT','UNKNOWN')", (company_id,)).fetchone()
            if unresolved:
                raise SourceError("RETRIEVAL_OUTCOME_UNRESOLVED")
            value = {"company_id": company_id, "id": uuid4().hex, "created_at": self.clock().isoformat(), "result": None}
            db.execute("INSERT INTO windows VALUES(?,?,?,?) ON CONFLICT(company_id) DO UPDATE SET id=excluded.id,created_at=excluded.created_at,result=NULL",
                       (company_id, value["id"], value["created_at"], None))
            return value

    async def _operation(self, company, window, operation, argument):
        try:
            client = self.retrieval or self.base._retriever()
        except RetrievalError:
            raise SourceError("DIRECT_PUBLIC_PROVIDER_UNAVAILABLE") from None
        if client.provider != "firecrawl-direct":
            raise SourceError("DIRECT_PUBLIC_PROVIDER_REQUIRED")
        identity = hashlib.sha256(json.dumps([company["id"], window["id"], operation, argument]).encode()).hexdigest()
        with self._db() as db:
            db.execute("BEGIN IMMEDIATE")
            old = db.execute("SELECT * FROM operations WHERE id=?", (identity,)).fetchone()
            if old:
                if old["state"] == "COMPLETE":
                    return json.loads(old["result"])
                raise SourceError(old["error_code"] or "RETRIEVAL_OUTCOME_UNRESOLVED")
            count = db.execute("SELECT COUNT(*) FROM operations WHERE company_id=? AND window_id=? AND operation=?",
                               (company["id"], window["id"], operation)).fetchone()[0]
            if count >= CAPS[operation]:
                raise SourceError("COMPANY_RETRIEVAL_CAP_REACHED")
            db.execute("INSERT INTO operations VALUES(?,?,?,?,?,?,?,?)",
                       (identity, company["id"], window["id"], operation, "IN_FLIGHT", None, None, self.clock().isoformat()))
        try:
            result = await client.search(argument, limit=5) if operation == "search" else await client.scrape(argument)
            if not isinstance(result, dict) or result.get("provider") != "firecrawl-direct" or not isinstance(result.get("documents"), list):
                raise SourceError("INVALID_PUBLIC_PROVIDER_RESULT")
            encoded = json.dumps(result)
            if len(encoded) > 2_000_000:
                raise SourceError("PUBLIC_RESPONSE_TOO_LARGE")
        except Exception as exc:
            code = str(getattr(exc, "code", "PUBLIC_RETRIEVAL_FAILED")).upper()
            code = code if re.fullmatch(r"[A-Z_]{1,70}", code) else "PUBLIC_RETRIEVAL_FAILED"
            rejected = isinstance(exc, RetrievalError) and (exc.http_status in {401, 403, 402} or exc.code in {"not_configured", "invalid_public_url"})
            with self._db() as db:
                db.execute("UPDATE operations SET state=?,error_code=? WHERE id=?", ("REJECTED" if rejected else "UNKNOWN", code, identity))
            raise SourceError(code) from None
        with self._db() as db:
            db.execute("UPDATE operations SET state='COMPLETE',result=? WHERE id=?", (encoded, identity))
        return result

    def company_status(self, company_id):
        company = self._company(company_id)
        with self._db() as db:
            window = db.execute("SELECT * FROM windows WHERE company_id=?", (company["id"],)).fetchone()
            rows = db.execute("SELECT operation,state,error_code FROM operations WHERE company_id=? AND window_id=?",
                              (company["id"], window["id"] if window else "")).fetchall()
        saved = json.loads(window["result"]) if window and window["result"] else {}
        pending_status = "OUTCOME_UNRESOLVED" if any(r["state"] in {"IN_FLIGHT", "UNKNOWN"} for r in rows) else "BLOCKED" if any(r["state"] == "REJECTED" for r in rows) else "IN_PROGRESS"
        return {"company_id": company["id"], "company": company["name"], "capability": company["v3_source_capability"],
                "status": saved.get("status", "NOT_CHECKED" if not window else pending_status),
                "checked_at": window["created_at"] if window else None,
                "provider_requests_reserved": len(rows), "provider_requests_completed": sum(r["state"] == "COMPLETE" for r in rows),
                "provider_requests_unresolved": sum(r["state"] in {"IN_FLIGHT", "UNKNOWN"} for r in rows),
                "search_reservations": sum(r["operation"] == "search" for r in rows),
                "scrape_reservations": sum(r["operation"] == "scrape" for r in rows),
                "caps_per_24_hours": dict(CAPS), "errors": sorted({r["error_code"] for r in rows if r["error_code"]} | set(saved.get("errors", []))),
                "official_ats_adapter_invocations": saved.get("official_ats_adapter_invocations", 0),
                "request_reservation_scope": "Direct Firecrawl only; official ATS adapter invocations are separate.",
                "jobs_returned": len(saved.get("jobs", [])),
                "verified_open_jobs": sum(j.get("open_verified") is True for j in saved.get("jobs", []))}

    def coverage(self):
        rows = [self.company_status(c["id"]) for c in self.watchlist()]
        return {"companies_configured": len(rows), "companies_checked": sum(c["checked_at"] is not None for c in rows),
                "companies_not_checked": sum(c["checked_at"] is None for c in rows),
                "official_ats_configured": sum(c["capability"] == "OFFICIAL_ATS" for c in rows), "companies": rows,
                "provider_requests_reserved": sum(c["provider_requests_reserved"] for c in rows),
                "scope": "Adapter coverage and current local cache state, not proof all employers have been verified."}

    def _page_job(self, document, company, original, retrieved_at):
        url = _official_url(document.get("url"), company)
        markdown = document.get("markdown") or ""
        parsed, reason = _structured(document, company, self.clock())
        record = {**original, "url": url, "application_url": url, "canonical_url": url, "description": markdown}
        status = "SOURCE_RETRIEVED" if markdown.strip() else "UNVERIFIED"
        if parsed:
            posting = parsed["job_posting"]
            locations = posting.get("jobLocation", [])
            locations = locations if isinstance(locations, list) else [locations]
            parts = [", ".join(str(v) for v in (place.get("address") or {}).values() if isinstance(v, str)) for place in locations if isinstance(place, dict)]
            identifier = posting.get("identifier") or {}
            record.update(title=posting["title"], description=html_text(posting["description"]), posted_at=posting.get("datePosted"),
                          deadline=posting.get("validThrough"), location="; ".join(parts) or "Unknown",
                          requisition_id=identifier.get("value") if isinstance(identifier, dict) else str(identifier),
                          employer_page_evidence=parsed)
            status = "OPEN_VERIFIED"
        elif CLOSED.search(markdown):
            status, reason = "CLOSED", "SOURCE_EXPLICITLY_CLOSED"
        elif RESTRICTED.search(markdown):
            status, reason = "UNVERIFIED", "ACCESS_RESTRICTED"
        job = normalize_job(record, source="employer_public", source_url=url, company=company["name"], company_id=company["id"], verification_status=status)
        job.update(retrieved_at=retrieved_at, verification_reason=reason or "Structured official JobPosting with future validity and visible current apply action.",
                   review_required=status != "OPEN_VERIFIED", retrieval_provider="firecrawl-direct")
        return job

    async def from_url(self, url, company_id, *, original=None):
        company = self._company(company_id)
        url = _official_url(url, company)
        window = self._window(company["id"])
        response = await self._operation(company, window, "scrape", url)
        documents = response["documents"]
        if not documents:
            raise SourceError("EMPTY_PUBLIC_PAGE")
        return self._page_job(documents[0], company, original or {"title": documents[0].get("title") or "Employer opportunity"}, response.get("retrieved_at") or self.clock().isoformat())

    async def company(self, company_id, limit=10):
        if type(limit) is not int or not 1 <= limit <= 30:
            raise SourceError("COMPANY_CANDIDATE_LIMIT_EXCEEDED")
        company = self._company(company_id)
        if company.get("ats"):
            jobs = await asyncio.to_thread(self._ats_jobs, company, limit=limit)
            return {"company_id": company["id"], "status": "OFFICIAL_ATS_COMPLETE", "jobs": jobs, "provider_requests_reserved": 0}
        window = self._window(company["id"])
        if window["result"]:
            result = json.loads(window["result"])
            if result.get("status") == "BLOCKED":
                raise SourceError((result.get("errors") or ["PUBLIC_RETRIEVAL_BLOCKED"])[0])
            return {**result, "jobs": result["jobs"][:limit], "cache_hit": True, "coverage": self.company_status(company["id"])}
        host = urlsplit(company["careers_url"]).hostname
        query = f'site:{host} ("software engineer" OR "backend" OR "applied AI" OR "platform engineer") United States'
        try:
            response = await self._operation(company, window, "search", query)
        except SourceError as exc:
            with self._db() as db:
                db.execute("UPDATE windows SET result=? WHERE company_id=? AND id=?", (json.dumps({"status": "BLOCKED", "jobs": [], "errors": [exc.code]}), company["id"], window["id"]))
            raise
        jobs, errors, rejected = [], [], 0
        for document in response["documents"]:
            try:
                url = _official_url(document.get("url"), company)
            except (ValueError, RetrievalError):
                rejected += 1
                continue
            if not ROLE.search(document.get("title") or ""):
                continue
            jobs.append(normalize_job({"title": document["title"], "description": document.get("description") or "", "url": url},
                                      source="employer_search", source_url=url, company=company["name"], company_id=company["id"]))
        jobs = deduplicate(jobs)[:limit]
        # A sparse search gets one official careers page, then at most one job
        # link found there. Login/CAPTCHA pages are never bypassed.
        if not jobs:
            try:
                home = await self.from_url(company["careers_url"], company["id"])
                if home["verification_status"] == "OPEN_VERIFIED":
                    jobs.append(home)
                elif home["verification_reason"] != "ACCESS_RESTRICTED":
                    for title, link in re.findall(r"\[([^\]]+)\]\((https?://[^\s)]+)\)", home["description"]):
                        if not ROLE.search(title):
                            continue
                        try:
                            url = _official_url(link, company)
                        except (ValueError, RetrievalError):
                            continue
                        jobs.append(normalize_job({"title": title, "url": url}, source="employer_search", source_url=url,
                                                  company=company["name"], company_id=company["id"]))
                    jobs = deduplicate(jobs)[:limit]
                else:
                    errors.append("ACCESS_RESTRICTED")
            except SourceError as exc:
                errors.append(exc.code)
        for index, job in enumerate(jobs[:2]):
            if job.get("open_verified"):
                continue
            try:
                jobs[index] = await self.from_url(job["application_url"], company["id"], original=job)
            except SourceError as exc:
                errors.append(exc.code)
                jobs[index] = {**job, "open_verified": False, "verification_status": "UNVERIFIED", "review_required": True, "verification_reason": exc.code}
                if exc.code in {"AUTHENTICATION_FAILED", "AUTHORIZATION_FAILED", "CREDIT_EXHAUSTED"}:
                    break
        result = {"company_id": company["id"], "status": "PARTIAL" if errors else "REVIEW_REQUIRED" if jobs and not all(j.get("open_verified") for j in jobs) else "COMPLETE" if jobs else "NO_JOB_LINKS_FOUND",
                  "jobs": jobs, "errors": sorted(set(errors)), "cross_domain_search_hits_excluded": rejected,
                  "captured_at": self.clock().isoformat(), "cache_hit": False}
        with self._db() as db:
            db.execute("UPDATE windows SET result=? WHERE company_id=? AND id=?", (json.dumps(result), company["id"], window["id"]))
        return {**result, "coverage": self.company_status(company["id"])}

    async def discover_company(self, company_id, limit=5, preferences=None):
        # Candidate preferences are deliberately not incorporated into a query.
        return (await self.company(company_id, limit))["jobs"]

    async def retrieve_job(self, job):
        company = self._company(job.get("company_id"))
        url = job.get("canonical_url") or job.get("application_url")
        identity = ats_identity(url) if url else None
        if company.get("ats"):
            if identity:
                if identity[:2] != (company["ats"], company["board_id"]):
                    raise SourceError("OFFICIAL_ATS_JOB_IDENTITY_REQUIRED")
            elif job.get("source_post_id") and company.get("ats") == "greenhouse":
                _official_url(url, company)
            else:
                raise SourceError("OFFICIAL_ATS_JOB_IDENTITY_REQUIRED")
            return await self.base.retrieve_job(job)
        return await self.from_url(url, company["id"], original=job)
