"""Bounded public-source discovery. Search visibility is not proof of an opening.

Official APIs: developers.greenhouse.io/job-board.html,
developers.ashbyhq.com/docs/public-job-posting-api, github.com/lever/postings-api.
No credentials, model calls, application POSTs or authenticated LinkedIn requests.
"""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import hashlib
import ipaddress
import json
from pathlib import Path
import re
import threading
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit, unquote
from uuid import uuid4

import httpx

from .providers import GreenhouseProvider, PolicyResearch, html_text, qualifications, mentioned_skills
from .retrieval import RetrievalClient, PUBLIC_JOB_QUERY_KEYS


def now():
    return datetime.now(timezone.utc).isoformat()


def company_key(value):
    return re.sub(r"[^a-z0-9]+", "-", str(value).casefold()).strip("-") or "unknown"


class DiscoveryError(RuntimeError):
    def __init__(self, code, *, retryable=False):
        self.code, self.retryable = code, retryable
        super().__init__(f"Discovery unavailable ({code})")


def canonical_url(value):
    """Remove tracking without discarding requisition query parameters."""
    if not isinstance(value, str) or len(value) > 4096:
        raise DiscoveryError("INVALID_PUBLIC_URL")
    value = value.strip().replace("&amp;", "&")
    for _ in range(3):
        try:
            parsed = urlsplit(value)
            host = (parsed.hostname or "").lower().rstrip(".")
            port = parsed.port
        except ValueError:
            raise DiscoveryError("INVALID_PUBLIC_URL") from None
        if (parsed.scheme not in {"https", "http"} or not host or parsed.username or parsed.password
                or any(c.isspace() or ord(c) < 32 for c in value) or "." not in host
                or host.endswith((".local", ".localhost", ".internal"))):
            raise DiscoveryError("INVALID_PUBLIC_URL")
        try:
            address = ipaddress.ip_address(host)
        except ValueError:
            address = None
        if address is not None and not address.is_global:
            raise DiscoveryError("INVALID_PUBLIC_URL")
        query = dict(parse_qsl(parsed.query, keep_blank_values=False))
        # LinkedIn's click wrappers sometimes carry a public destination URL.
        target = next((query[k] for k in ("url", "redirect", "redirectUrl", "destination")
                       if k in query and query[k].startswith(("https://", "http://"))), None)
        if (host == "linkedin.com" or host.endswith(".linkedin.com")) and target:
            value = unquote(target)
            continue
        if host in {"linkedin.com", "www.linkedin.com"}:
            match = re.search(r"/(?:comm/)?jobs/view/(?:[^/]*-)?(\d+)", parsed.path)
            job_id = match.group(1) if match else query.get("currentJobId")
            if job_id and str(job_id).isdigit():
                return f"https://www.linkedin.com/jobs/view/{job_id}"
        if host == "boards.greenhouse.io":
            host = "job-boards.greenhouse.io"
        kept = [(k, v) for k, v in query.items() if k.casefold() in PUBLIC_JOB_QUERY_KEYS
                and re.fullmatch(r"[A-Za-z0-9_.-]{1,160}", v)]
        authority = host + (f":{port}" if port and port not in {80, 443} else "")
        return urlunsplit(("https" if parsed.scheme == "https" else "http", authority,
                           parsed.path.rstrip("/") or "/", urlencode(sorted(kept)), ""))
    raise DiscoveryError("INVALID_PUBLIC_URL")


def ats_identity(url):
    parsed = urlsplit(canonical_url(url))
    pieces = [part for part in parsed.path.split("/") if part]
    if parsed.hostname in {"job-boards.greenhouse.io", "boards.greenhouse.io"} and len(pieces) >= 3 and pieces[1] == "jobs":
        return "greenhouse", pieces[0], pieces[2]
    if parsed.hostname == "jobs.ashbyhq.com" and len(pieces) >= 2:
        return "ashby", pieces[0], pieces[1]
    if parsed.hostname in {"jobs.lever.co", "jobs.eu.lever.co"} and len(pieces) >= 2:
        return "lever-eu" if parsed.hostname == "jobs.eu.lever.co" else "lever", pieces[0], pieces[1]
    return None


# The 25 names are the user's literal confirmed starter list. Unknown ATS IDs
# remain None. These careers entry points are configured sources, not claims
# that every board or every role was successfully fetched this run.
_STARTERS = [
    ("Amazon", "https://www.amazon.jobs/"), ("Google", "https://www.google.com/about/careers/applications/"),
    ("Microsoft", "https://careers.microsoft.com/"), ("Meta", "https://www.metacareers.com/"),
    ("Apple", "https://www.apple.com/careers/"), ("NVIDIA", "https://www.nvidia.com/en-us/about-nvidia/careers/"),
    ("Adobe", "https://careers.adobe.com/"), ("Salesforce", "https://careers.salesforce.com/"),
    ("Oracle", "https://www.oracle.com/careers/"), ("ServiceNow", "https://careers.servicenow.com/"),
    ("LinkedIn", "https://careers.linkedin.com/"), ("Snap", "https://careers.snap.com/"),
    ("Pinterest", "https://www.pinterestcareers.com/"), ("Uber", "https://www.uber.com/us/en/careers/"),
    ("Airbnb", "https://careers.airbnb.com/"), ("DoorDash", "https://careersatdoordash.com/"),
    ("Atlassian", "https://www.atlassian.com/company/careers"),
    ("Palo Alto Networks", "https://jobs.paloaltonetworks.com/"), ("Cisco", "https://jobs.cisco.com/"),
    ("Intuit", "https://jobs.intuit.com/"), ("PayPal", "https://careers.pypl.com/"),
    ("Visa", "https://corporate.visa.com/en/careers.html"), ("Walmart Global Tech", "https://careers.walmart.com/technology"),
    ("Expedia", "https://careers.expediagroup.com/"), ("Capital One", "https://www.capitalonecareers.com/"),
]
_RECOVERED = [
    ("Stripe", "https://stripe.com/jobs"), ("Databricks", "https://www.databricks.com/company/careers"),
    ("Snowflake", "https://careers.snowflake.com/"), ("Workday", "https://www.workday.com/en-us/company/careers/overview.html"),
    ("Qualcomm", "https://www.qualcomm.com/company/careers"),
]
_DEMOS = [
    ("Anthropic", "https://www.anthropic.com/careers", "greenhouse", "anthropic"),
    ("Ramp", "https://ramp.com/careers", "ashby", "ramp"),
    ("Palantir", "https://www.palantir.com/careers/", "lever", "palantir"),
]


def _company(name, url, origin, ats=None, board=None):
    return {"id": company_key(name), "name": name, "careers_url": url, "ats": ats, "board_id": board,
            "retrieval_method": "public_ats" if ats else "public_careers", "origin": origin,
            "source_url": url, "last_attempted_at": None, "last_successful_at": None,
            "verification_status": "CONFIGURED", "policy_sources": [PolicyResearch.GOOGLE_URL] if name == "Google" else []}


def normalize_job(record, *, source="manual", source_url=None, company=None, company_id=None,
                  verification_status="UNVERIFIED", message_id=None):
    result = dict(record)
    label = company or result.get("company") or "Unknown"
    cid = company_id or result.get("company_id") or company_key(label)
    url = result.get("canonical_url") or result.get("application_url") or result.get("url")
    url = canonical_url(url) if url else None
    source_url = canonical_url(source_url) if source_url else None
    req = result.get("requisition_id") or result.get("source_post_id")
    if not req and url:
        identity = ats_identity(url)
        req = identity[2] if identity else dict(parse_qsl(urlsplit(url).query)).get("gh_jid")
    description = str(result.get("description") or "")
    if "<" in description and re.search(r"</?(p|div|li|h[1-6])\b", description, re.I):
        description = html_text(description)
    required, preferred, classified = qualifications(description)
    identity = f"{cid}|{req}" if req else url or f"manual|{cid}|{result.get('title')}|{description}"
    stamp = now()
    provenance = list(result.get("provenance") or [])
    proof = {"source": source, "source_url": source_url or url, "retrieved_at": stamp, "mode": "LIVE" if source != "manual_text" else "LOCAL"}
    if message_id:
        proof["source_message_id"] = message_id
    if proof not in provenance:
        provenance.append(proof)
    result.update({"id": "v2-job-" + hashlib.sha256(identity.encode()).hexdigest()[:24], "company_id": cid,
                   "company": label, "title": str(result.get("title") or "Untitled opportunity"),
                   "requisition_id": str(req) if req else None, "canonical_url": url, "application_url": url,
                   "location": result.get("location") or "Unknown", "description": description,
                   "requirements": result.get("requirements", required), "preferred": result.get("preferred", preferred),
                   "requirements_classified": result.get("requirements_classified", classified),
                   "mentioned_skills": mentioned_skills(description), "qualification_extraction": "HEURISTIC",
                   "seniority": result.get("seniority") or "unknown", "deadline": result.get("deadline"),
                   "posted_at": result.get("posted_at"), "mode": proof["mode"], "provider": source,
                   "source_url": source_url or url, "provenance": provenance, "retrieved_at": stamp,
                   "last_seen_at": stamp, "verification_status": verification_status,
                   "open_verified": verification_status == "OPEN_VERIFIED", "content_hash": hashlib.sha256(description.encode()).hexdigest()})
    return result


def deduplicate(jobs):
    """Union duplicate identities, preserving every provenance and stronger proof."""
    output, keys = [], {}
    ranks = {"UNVERIFIED": 0, "SOURCE_RETRIEVED": 1, "OPEN_VERIFIED": 2, "CLOSED": 3}
    for job in jobs:
        identifiers = []
        if job.get("canonical_url"):
            identifiers.append(("url", canonical_url(job["canonical_url"])))
        if job.get("requisition_id"):
            identifiers.append(("req", company_key(job["company_id"]), str(job["requisition_id"]).casefold()))
        identifiers.append(("id", job["id"]))
        matches = {keys[key] for key in identifiers if key in keys}
        index = min(matches) if matches else len(output)
        if not matches:
            output.append(dict(job))
        else:
            originals = [output[i] for i in sorted(matches)] + [job]
            chosen = max(originals, key=lambda item: (ranks.get(item.get("verification_status"), 0), len(item.get("description", ""))))
            merged = dict(chosen)
            seen = set()
            merged["provenance"] = []
            for item in originals:
                for proof in item.get("provenance", []):
                    key = json.dumps(proof, sort_keys=True)
                    if key not in seen:
                        seen.add(key)
                        merged["provenance"].append(proof)
            output[index] = merged
            for old in matches - {index}:
                output[old] = None
                for key, target in list(keys.items()):
                    if target == old:
                        keys[key] = index
        for key in identifiers:
            keys[key] = index
    return [item for item in output if item is not None]


class V2Discovery:
    def __init__(self, data_dir, retrieval=None, http_client=None, hosted_research=None):
        self.directory = Path(data_dir) / "v2-discovery"
        self.directory.mkdir(parents=True, exist_ok=True)
        self.retrieval = retrieval
        self.hosted_research = hosted_research
        self.http_client = http_client
        self._lock = threading.RLock()
        self.path = self.directory / "companies.json"
        if not self.path.exists():
            companies = [_company(name, url, "recovered_starter") for name, url in _STARTERS]
            companies += [_company(name, url, "recovered_sheet") for name, url in _RECOVERED]
            companies += [_company(name, url, "verified_demo", ats, board) for name, url, ats, board in _DEMOS]
            airbnb = next(row for row in companies if row["id"] == "airbnb")
            airbnb.update(ats="greenhouse", board_id="airbnb", retrieval_method="public_ats")
            self._save(companies)

    def _save(self, records):
        temporary = self.path.with_suffix("." + uuid4().hex + ".tmp")
        temporary.write_text(json.dumps(records, indent=2), encoding="utf-8")
        temporary.replace(self.path)

    def watchlist(self, include_demo=False):
        with self._lock:
            rows = json.loads(self.path.read_text(encoding="utf-8"))
        return rows if include_demo else [row for row in rows if row["origin"] != "verified_demo"]

    def demo_companies(self):
        return [row for row in self.watchlist(True) if row["id"] in {"airbnb", "anthropic", "ramp", "palantir"}]

    def configure_company(self, record):
        value = {key: record[key] for key in ("id", "name", "careers_url", "ats", "board_id") if key in record}
        if not value.get("name"):
            raise DiscoveryError("COMPANY_NAME_REQUIRED")
        cid = company_key(value.get("id") or value["name"])
        value["careers_url"] = canonical_url(value["careers_url"])
        if value.get("ats") not in {None, "greenhouse", "ashby", "lever", "lever-eu"}:
            raise DiscoveryError("UNSUPPORTED_ATS")
        if value.get("ats") and not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", str(value.get("board_id", ""))):
            raise DiscoveryError("INVALID_BOARD_IDENTIFIER")
        row = {**_company(value["name"], value["careers_url"], "user_configured"), **value, "id": cid,
               "origin": "user_configured", "verification_status": "CONFIGURED"}
        with self._lock:
            records = self.watchlist(True)
            records = [item for item in records if item["id"] != cid] + [row]
            self._save(records)
        return row

    def _record_attempt(self, company, success):
        with self._lock:
            records = self.watchlist(True)
            for row in records:
                if row["id"] == company["id"]:
                    row["last_attempted_at"] = now()
                    if success:
                        row["last_successful_at"] = row["last_attempted_at"]
                    row["verification_status"] = "RETRIEVED" if success else "RETRIEVAL_FAILED"
            self._save(records)

    def _get_json(self, url, params=None):
        client = self.http_client or httpx.Client(timeout=25, follow_redirects=False, trust_env=False)
        try:
            response = client.get(url, params=params, timeout=25, follow_redirects=False)
            if response.status_code in {404, 410}:
                raise DiscoveryError("SOURCE_NOT_FOUND")
            if response.status_code != 200:
                raise DiscoveryError("PUBLIC_API_REJECTED", retryable=response.status_code in {408, 429} or response.status_code >= 500)
            data = response.json()
            if not isinstance(data, (dict, list)):
                raise DiscoveryError("INVALID_PUBLIC_RESPONSE")
            return data
        except httpx.HTTPError:
            raise DiscoveryError("PUBLIC_API_UNAVAILABLE", retryable=True) from None
        except ValueError:
            raise DiscoveryError("INVALID_PUBLIC_RESPONSE") from None
        finally:
            if self.http_client is None:
                client.close()

    @staticmethod
    def _limit(limit):
        if type(limit) is not int or not 1 <= limit <= 10:
            raise DiscoveryError("BATCH_LIMIT_EXCEEDED")

    def _ats_jobs(self, company, limit=5, preferences=None, job_id=None):
        ats, board = company["ats"], company["board_id"]
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", str(board)):
            raise DiscoveryError("INVALID_BOARD_IDENTIFIER")
        if ats == "greenhouse":
            if not job_id:
                try:
                    jobs = GreenhouseProvider(self.http_client, limit=limit).discover(board, preferences)
                except httpx.HTTPError:
                    raise DiscoveryError("PUBLIC_API_UNAVAILABLE", retryable=True) from None
                return [normalize_job(job, source=ats, source_url=job["source_url"], company=company["name"], company_id=company["id"], verification_status="OPEN_VERIFIED") for job in jobs]
            if not str(job_id).isdigit():
                raise DiscoveryError("INVALID_JOB_IDENTIFIER")
            source = f"{GreenhouseProvider.BASE_URL}/{board}/jobs/{job_id}"
            record = self._get_json(source)
            jobs = [{"title": record.get("title"), "description": html_text(record.get("content", "")),
                     "requisition_id": str(record.get("requisition_id") or record.get("internal_job_id") or job_id),
                     "source_post_id": str(job_id), "application_url": record.get("absolute_url"),
                     "location": (record.get("location") or {}).get("name"), "posted_at": record.get("first_published")}]
        elif ats == "ashby":
            source = f"https://api.ashbyhq.com/posting-api/job-board/{board}"
            payload = self._get_json(source)
            if not isinstance(payload, dict) or not isinstance(payload.get("jobs"), list):
                raise DiscoveryError("INVALID_PUBLIC_RESPONSE")
            jobs = [{"title": row.get("title"), "description": row.get("descriptionPlain") or html_text(row.get("descriptionHtml", "")),
                     "requisition_id": row.get("id"), "source_post_id": row.get("id"), "application_url": row.get("jobUrl"),
                     "location": row.get("location"), "posted_at": row.get("publishedAt"), "workplace_type": row.get("workplaceType")}
                    for row in payload["jobs"] if row.get("isListed") is True and (not job_id or row.get("id") == job_id)]
        else:
            host = "api.eu.lever.co" if ats == "lever-eu" else "api.lever.co"
            source = f"https://{host}/v0/postings/{board}"
            if job_id:
                if not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", job_id):
                    raise DiscoveryError("INVALID_JOB_IDENTIFIER")
                source += "/" + job_id
            payload = self._get_json(source, {"mode": "json"})
            rows = payload if isinstance(payload, list) else [payload]
            jobs = []
            for row in rows:
                description = row.get("descriptionPlain") or html_text(row.get("description", ""))
                description += "\n" + "\n".join(str(item.get("text", "")) + "\n" + html_text(item.get("content", "")) for item in row.get("lists", []))
                description += "\n" + (row.get("additionalPlain") or html_text(row.get("additional", "")))
                jobs.append({"title": row.get("text"), "description": description.strip(), "requisition_id": row.get("id"),
                             "source_post_id": row.get("id"), "application_url": row.get("hostedUrl"),
                             "location": (row.get("categories") or {}).get("location"), "posted_at": None})
        if job_id and not jobs:
            raise DiscoveryError("SOURCE_NOT_FOUND")
        words = {word.casefold() for role in (preferences or {}).get("roles", ["engineer", "software", "backend", "full stack", "machine learning"]) for word in role.split()}
        jobs.sort(key=lambda row: (-len(words & set(re.findall(r"[a-z]+", str(row.get("title", "")).casefold()))), str(row.get("title", ""))))
        return [normalize_job(job, source=ats, source_url=source, company=company["name"], company_id=company["id"], verification_status="OPEN_VERIFIED") for job in jobs[:limit] if job.get("description") and job.get("application_url")]

    async def discover_company(self, company_id, limit=5, preferences=None):
        self._limit(limit)
        company = next((row for row in self.watchlist(True) if row["id"] == company_key(company_id)), None)
        if not company:
            raise DiscoveryError("COMPANY_NOT_CONFIGURED")
        try:
            if company.get("ats"):
                result = await asyncio.to_thread(self._ats_jobs, company, limit, preferences)
            else:
                page = await self._retriever().scrape(company["careers_url"])
                text = "\n".join(document.get("markdown") or "" for document in page["documents"])
                result = self._page_links(text, company, limit, company["careers_url"])
            self._record_attempt(company, True)
            return deduplicate(result)
        except Exception:
            self._record_attempt(company, False)
            raise

    def _retriever(self):
        if self.retrieval is None:
            self.retrieval = RetrievalClient()
        return self.retrieval

    @staticmethod
    def _page_links(text, company, limit, source_url):
        jobs = []
        for label, url in re.findall(r"\[([^\]]+)\]\((https?://[^\s)]+)\)", text):
            if not re.search(r"engineer|developer|machine learning|data scientist|forward.deployed", label, re.I):
                continue
            try:
                jobs.append(normalize_job({"title": label, "url": url}, source="public_careers", company=company["name"],
                                          company_id=company["id"], source_url=source_url))
            except DiscoveryError:
                continue
            if len(jobs) >= limit:
                break
        return jobs

    async def startups(self, limit=5):
        self._limit(limit)
        query = 'US startup backend full stack applied AI machine learning forward deployed customer data platform engineer 0-4 years jobs Seed Series A Series B -"senior staff"'
        response = await self._retriever().search(query, limit=limit)
        rows = []
        for document in response["documents"]:
            title = document.get("title") or "Startup opportunity"
            rows.append(normalize_job({"title": title, "description": document.get("description") or "", "url": document["url"]},
                                      source="startup_search", source_url=document["url"]))
        return deduplicate(rows)

    async def nasiko(self, query, limit=1, workflow_id=None, activity_id=None):
        """A separately selected source; never replaces scheduled direct search."""
        if self.hosted_research is None:
            raise DiscoveryError("NASIKO_NOT_CONFIGURED")
        response = await self.hosted_research.search(query, limit=limit, workflow_id=workflow_id, activity_id=activity_id)
        rows = []
        for document in response.get("documents", []):
            if not document.get("url"):
                continue
            job = normalize_job({"title": document.get("title") or "Public opportunity", "description": document.get("description") or document.get("markdown") or "",
                                 "url": document["url"], "nasiko": response.get("nasiko", {}), "correlation": response.get("correlation", {})},
                                source="nasiko", source_url=document["url"])
            job["provenance"][-1]["nasiko"] = response.get("nasiko", {})
            rows.append(job)
        return deduplicate(rows)

    async def manual(self, url=None, description=None, title=None, company=None):
        if not url and not (isinstance(description, str) and description.strip()):
            raise DiscoveryError("JOB_URL_OR_DESCRIPTION_REQUIRED")
        job = normalize_job({"title": title or (description.splitlines()[0][:200] if description else "Manual opportunity"),
                             "description": description or "", "url": url}, company=company,
                            source="manual_url" if url else "manual_text")
        return await self.retrieve_job(job) if url and not description else job

    async def retrieve_job(self, job):
        url = job.get("canonical_url") or job.get("application_url")
        if not url:
            return dict(job)
        url = canonical_url(url)
        host = urlsplit(url).hostname
        if host == "linkedin.com" or host.endswith(".linkedin.com"):
            return {**job, "verification_status": "UNVERIFIED", "open_verified": False,
                    "verification_reason": "Employer URL required; authenticated LinkedIn pages are not retrieved."}
        identity = ats_identity(url)
        company = next((row for row in self.watchlist(True) if row["id"] == job.get("company_id")), None)
        if not identity and company and not company.get("ats"):
            # The autonomous verifier and preparation must use the same reviewed
            # employer adapter. Resolve metadata in memory; preserve the user's
            # stored watchlist and never infer a board from an arbitrary URL.
            from .employer_sources import MAPPINGS
            mapping = MAPPINGS.get(company["id"], {})
            query_post = dict(parse_qsl(urlsplit(url).query)).get("gh_jid")
            source_post = job.get("source_post_id")
            if mapping.get("kind") == "greenhouse" and (query_post or source_post):
                configured = urlsplit(company["careers_url"])
                parsed = urlsplit(url)
                if (parsed.scheme != "https" or parsed.port not in {None, 443}
                        or host.removeprefix("www.") != (configured.hostname or "").removeprefix("www.")):
                    raise DiscoveryError("EMPLOYER_HOST_MISMATCH")
                if query_post and source_post and str(query_post) != str(source_post):
                    raise DiscoveryError("CONFLICTING_ATS_IDENTITY")
                post, board = str(query_post or source_post), str(mapping.get("board") or "")
                if not post.isdigit() or not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", board):
                    raise DiscoveryError("INVALID_ATS_IDENTITY")
                identity = ("greenhouse", board, post)
        if not identity and company and company.get("ats"):
            post = job.get("source_post_id") or dict(parse_qsl(urlsplit(url).query)).get("gh_jid")
            if post:
                identity = (company["ats"], company["board_id"], str(post))
        if identity:
            ats, board, post = identity
            company = next((row for row in self.watchlist(True) if row.get("ats") == ats and row.get("board_id") == board),
                           _company(job.get("company") if job.get("company") not in {None, "Unknown"} else board,
                                    url, "manual_url", ats, board))
            try:
                rows = await asyncio.to_thread(self._ats_jobs, company, 1, None, post)
            except DiscoveryError as exc:
                if exc.code == "SOURCE_NOT_FOUND":
                    return {**job, "verification_status": "CLOSED", "open_verified": False, "retrieved_at": now()}
                raise
            if rows:
                return {**rows[0], "provenance": job.get("provenance", []) + rows[0]["provenance"]}
        result = await self._retriever().scrape(url)
        markdown = "\n".join(doc.get("markdown") or "" for doc in result["documents"])
        if not markdown.strip():
            raise DiscoveryError("EMPTY_JOB_DESCRIPTION")
        closed = bool(re.search(r"no longer (?:accepting applications|available)|position (?:has been |is )filled|job (?:has )?closed", markdown, re.I))
        headings = re.findall(r"^#\s+(.+)$", markdown, re.M)
        result = normalize_job({**job, "description": markdown, "title": headings[0] if headings and job.get("title") in {None, "Manual opportunity"} else job.get("title")},
                               source="public_jd", source_url=url, verification_status="CLOSED" if closed else "SOURCE_RETRIEVED")
        result["verification_reason"] = "Public source retrieved; page availability alone does not confirm an open application."
        return result

    async def research_policy(self, job):
        research = PolicyResearch(self.directory, client=self.http_client)
        policy = await asyncio.to_thread(research.research, company_key(job.get("company_id") or job.get("company")), "live")
        policy["source_excerpt"] = policy.get("excerpt", "")
        policy["limits"] = {"application_limit": policy.get("application_limit"), "window_days": policy.get("window_days")}
        policy["cooldown"] = {"reapply_days": policy.get("reapply_days")}
        policy["provenance"] = [{"source_url": policy.get("source_url"), "checked_at": policy.get("checked_at"), "mode": policy["mode"]}]
        if policy["status"] == "UNKNOWN":
            policy["source_url"] = job.get("source_url") or job.get("canonical_url")
            policy["research_excerpt"] = "\n".join(line for line in job.get("description", "").splitlines()
                                                       if re.search(r"referr|re.?apply|application limit|hiring process", line, re.I))[:1800]
            policy["verification_reason"] = "Unreviewed source evidence; no numeric restriction or referral prerequisite inferred."
            company = next((row for row in self.watchlist(True) if row["id"] == company_key(job.get("company_id") or job.get("company"))), None)
            if not company:
                policy["research_status"] = "OFFICIAL_DOMAIN_NOT_CONFIGURED"
                return policy
            official = canonical_url(company["careers_url"])
            domain = urlsplit(official).hostname
            cache_path = self.directory / ("policy-public-" + company["id"] + ".json")

            def persist(value):
                temporary = cache_path.with_suffix("." + uuid4().hex + ".tmp")
                temporary.write_text(json.dumps(value), encoding="utf-8")
                temporary.replace(cache_path)

            def allowed(value):
                try:
                    url = canonical_url(value)
                except DiscoveryError:
                    return None
                host = urlsplit(url).hostname
                return url if host == domain or host.endswith("." + domain) else None

            # Checkpoint the search separately from the page retrieval. A
            # process interruption with an unrecorded result cannot silently
            # repeat a possibly billed Firecrawl operation on restart.
            with self._lock:
                cached = json.loads(cache_path.read_text(encoding="utf-8")) if cache_path.exists() else {}
                fresh = cached.get("official") == official and (datetime.now(timezone.utc)-datetime.fromisoformat(cached.get("at", "2000-01-01T00:00:00+00:00"))).total_seconds() < 86400
                if fresh and cached.get("phase") == "COMPLETE":
                    return {**cached["policy"], "research_cache_hit": True}
                if fresh and cached.get("phase") in {"SEARCH_PENDING", "SCRAPE_PENDING", "FAILED"}:
                    raise DiscoveryError(cached.get("error_code", "PUBLIC_POLICY_OUTCOME_UNCERTAIN"))
                if not fresh:
                    cached = {"version": 1, "official": official, "at": now(), "phase": "SEARCH_PENDING"}
                    persist(cached)
            try:
                if cached["phase"] == "SEARCH_PENDING":
                    # Only public configured company-domain terms leave this
                    # process; no candidate or mailbox data enters retrieval.
                    query = f"site:{domain} careers hiring application limit referral reapply policy"
                    found = await self._retriever().search(query, limit=2)
                    selected = next((url for document in found.get("documents", [])[:2]
                                     if (url := allowed(document.get("url", "")))), None)
                    cached.update(phase="SEARCH_COMPLETE", selected=selected,
                                  provider=found.get("provider"), search_at=found.get("retrieved_at") or now())
                    with self._lock:
                        persist(cached)
                selected = cached.get("selected")
                policy.update(research_status="NO_OFFICIAL_SOURCE_FOUND", research_cache_hit=False,
                              retrieval_bounds={"search_requests": 1, "search_limit": 2, "max_scrapes": 1})
                if selected:
                    with self._lock:
                        cached["phase"] = "SCRAPE_PENDING"
                        persist(cached)
                    page = await self._retriever().scrape(selected)
                    documents = [document for document in page.get("documents", [])
                                 if allowed(document.get("url") or selected)]
                    if not documents:
                        raise DiscoveryError("PUBLIC_POLICY_REDIRECT_OUTSIDE_OFFICIAL_DOMAIN")
                    source = "\n".join(document.get("markdown") or "" for document in documents)
                    relevant = [line for line in source.splitlines() if re.search(r"referr|re.?apply|application.{0,30}limit|hiring process|cool.?down", line, re.I)]
                    excerpt = "\n".join(relevant).encode("utf-8")[:6000].decode("utf-8", errors="ignore")
                    policy.update(source_url=selected, source_excerpt=excerpt, research_excerpt=excerpt,
                                  research_status="OFFICIAL_SOURCE_RETRIEVED", checked_at=page.get("retrieved_at") or now(),
                                  source_content_sha256=hashlib.sha256(source.encode("utf-8")).hexdigest())
                    policy["provenance"].append({"source_url": selected, "checked_at":policy["checked_at"],
                                                 "provider":page.get("provider"), "mode":"LIVE", "verified":False})
                # Discovery/extraction is evidence for human review, never a
                # verified numeric hiring rule or referral prerequisite.
                cached.update(phase="COMPLETE",policy=policy)
                with self._lock:
                    persist(cached)
            except Exception as exc:
                safe_code = re.sub(r"[^A-Z0-9_]", "_", str(getattr(exc,"code","PUBLIC_POLICY_RETRIEVAL_FAILED")).upper())[:70]
                cached.update(phase="FAILED",error_code=safe_code)
                with self._lock:
                    persist(cached)
                raise DiscoveryError(safe_code) from None
        return policy
