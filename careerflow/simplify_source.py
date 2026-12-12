"""Original read-only Simplify ingestion; upstream listings stay in private local storage.

The public repository has no detected license at the reviewed revision. Its
README invites job tracking; this client reads public facts for the user's local
search and does not redistribute the upstream dataset or source implementation.
"""
from __future__ import annotations
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo
from urllib.parse import urlsplit, parse_qsl
import hashlib
import json
import re
import sqlite3
import threading
import httpx
from .v2_discovery import normalize_job, canonical_url, company_key, DiscoveryError

UTC = timezone.utc
REPO = "SimplifyJobs/New-Grad-Positions"
LISTINGS_PATH = ".github/scripts/listings.json"
SOURCE_URL = "https://github.com/" + REPO
MAX_BYTES = 25_000_000


def _date(value):
    try:
        if type(value) in {int, float}:
            return datetime.fromtimestamp(value, UTC)
        result = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return result.replace(tzinfo=UTC) if result.tzinfo is None else result.astimezone(UTC)
    except (ValueError, TypeError, OverflowError, OSError):
        return None


def eligibility_indicators(record, text=""):
    sponsorship = record.get("sponsorship") or "UNKNOWN"
    combined = str(record.get("title", "")) + " " + text
    return {"source_sponsorship": sponsorship,
            "citizenship_requirement": "US_CITIZEN_REQUIRED" if sponsorship == "U.S. Citizenship is Required" else "REVIEW_EXPLICIT_TEXT" if re.search(r"citizenship|citizen", combined, re.I) else "UNKNOWN",
            "sponsorship": "OFFERED_BY_SOURCE" if sponsorship == "Offers Sponsorship" else "NOT_OFFERED_BY_SOURCE" if sponsorship == "Does Not Offer Sponsorship" else "UNKNOWN",
            "clearance": "REVIEW_EXPLICIT_TEXT" if re.search(r"clearance|TS/SCI|top.secret", combined, re.I) else "UNKNOWN",
            "graduation_years": sorted(set(re.findall(r"20(?:2[4-9]|3[0-2])", combined))),
            "degrees": record.get("degrees") if isinstance(record.get("degrees"), list) else [],
            "candidate_eligibility": "NOT_INFERRED", "employer_confirmation_required": True}


class SimplifySource:
    def __init__(self, directory, http_client=None, clock=None):
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=True)
        self.path = self.directory / "simplify.sqlite3"
        self.client = http_client
        self.clock = clock or (lambda: datetime.now(UTC))
        self._lock = threading.RLock()
        with sqlite3.connect(self.path) as db:
            db.executescript("CREATE TABLE IF NOT EXISTS state(id TEXT PRIMARY KEY,data TEXT); CREATE TABLE IF NOT EXISTS listings(id TEXT PRIMARY KEY,first_seen TEXT,record_hash TEXT);")

    def _get(self, url):
        own = self.client is None
        client = self.client or httpx.Client(timeout=35, follow_redirects=False, trust_env=False)
        try:
            r = client.get(url, timeout=35, follow_redirects=False)
            if r.status_code != 200:
                raise ValueError("SOURCE_RATE_LIMITED" if r.status_code in {403,429} else "SOURCE_HTTP_" + str(r.status_code))
            if len(r.content) > MAX_BYTES:
                raise ValueError("SOURCE_RESPONSE_TOO_LARGE")
            return r
        finally:
            if own:
                client.close()

    def _saved(self):
        with sqlite3.connect(self.path) as db:
            row = db.execute("SELECT data FROM state WHERE id='source'").fetchone()
        return json.loads(row[0]) if row else {}

    def fetch(self):
        with self._lock:
            return self._fetch()

    def _fetch(self):
        stamp = self.clock().isoformat()
        previous = self._saved()
        try:
            meta = self._get("https://api.github.com/repos/" + REPO).json()
            branch = meta["default_branch"]
            if not re.fullmatch(r"[A-Za-z0-9_./-]{1,180}", branch) or ".." in branch:
                raise ValueError("INVALID_DEFAULT_BRANCH")
            tree = self._get("https://api.github.com/repos/" + REPO + "/git/trees/" + branch + "?recursive=1").json()
            if tree.get("truncated"):
                raise ValueError("INCOMPLETE_REPOSITORY_TREE")
            file = next((x for x in tree.get("tree", []) if x.get("path") == LISTINGS_PATH and x.get("type") == "blob"), None)
            if not file or not re.fullmatch(r"[0-9a-f]{40}", str(file.get("sha"))):
                raise ValueError("STRUCTURED_LISTINGS_MISSING")
            if file.get("size", MAX_BYTES+1) > MAX_BYTES:
                raise ValueError("SOURCE_RESPONSE_TOO_LARGE")
            licenses = [x["path"] for x in tree.get("tree", []) if re.search(r"(?:^|/)(?:license|licence|copying|notice)(?:[.]|$)", x.get("path", ""), re.I)]
            license_review = {"github_license": (meta.get("license") or {}).get("spdx_id"), "license_files": licenses,
                              "status": "LICENSE_REQUIRES_REVIEW" if licenses or meta.get("license") else "NO_LICENSE_FOUND",
                              "usage": "READ_ONLY_LOCAL_JOB_TRACKING", "upstream_redistributed": False,
                              "attribution": SOURCE_URL, "checked_at": stamp}
            raw_path = self.directory / (file["sha"] + ".json")
            cache_hit = raw_path.is_file()
            if cache_hit:
                raw = raw_path.read_bytes()
            else:
                raw = self._get("https://raw.githubusercontent.com/" + REPO + "/" + branch + "/" + LISTINGS_PATH).content
            actual = hashlib.sha1(b"blob " + str(len(raw)).encode() + b"\0" + raw).hexdigest()
            if actual != file["sha"]:
                raise ValueError("SOURCE_REVISION_CHANGED_DURING_READ")
            records = json.loads(raw)
            if not isinstance(records, list) or len(records) > 100_000:
                raise ValueError("INVALID_LISTINGS_SCHEMA")
            if not cache_hit:
                raw_path.write_bytes(raw)
            normalized_path = self.directory / (file["sha"] + ".normalized.json")
            unchanged = previous.get("revision") == file["sha"] and normalized_path.is_file()
            if unchanged:
                normalized = json.loads(normalized_path.read_text(encoding="utf-8"))
                for job in normalized:
                    job["new_since_previous"] = False
                invalid, normalized_now = previous.get("invalid_records", 0), 0
            else:
                normalized, invalid = [], 0
                with sqlite3.connect(self.path) as db:
                    for record in records:
                        try:
                            job = self._normalize(record, stamp, db)
                            normalized.append(job)
                        except (KeyError, ValueError, TypeError, DiscoveryError):
                            invalid += 1
                normalized_now = len(normalized)
                normalized_path.write_text(json.dumps(normalized, ensure_ascii=False), encoding="utf-8")
            today = self.clock().astimezone(ZoneInfo("America/Los_Angeles")).date()
            fresh = []
            for job in normalized:
                posted = _date(job.get("posted_at"))
                age = (today - posted.astimezone(ZoneInfo("America/Los_Angeles")).date()).days if posted else None
                job["source_age_days"] = age
                job["freshness"] = "0D_1D_2D" if age in {0,1,2} else "UNKNOWN_DATE" if age is None else "OLDER" if age >= 0 else "FUTURE_DATE_REVIEW"
                if age in {0,1,2} and job.get("active") is True and job.get("source_visible") is not False:
                    fresh.append(job)
            result = {"source_id": "simplify", "status": "SUCCESS", "jobs": fresh,
                      "counts": {"records_retrieved": len(records), "records_normalized": len(normalized), "records_normalized_this_run": normalized_now,
                                 "invalid_records": invalid, "active_records": sum(x.get("active") is True for x in normalized),
                                 "fresh_records": len(fresh), "fresh_new_records": sum(x["new_since_previous"] for x in fresh),
                                 "closed_records": sum(x.get("active") is False for x in normalized), "employer_verified": 0},
                      "revision": file["sha"], "tree_revision": tree["sha"], "default_branch": branch,
                      "content_hash": hashlib.sha256(raw).hexdigest(), "cache_hit": cache_hit, "unchanged_revision": unchanged,
                      "license_review": license_review, "checked_at": stamp, "source_url": SOURCE_URL + "/blob/" + branch + "/" + LISTINGS_PATH,
                      "invalid_records": invalid, "error_code": None, "source_update_at": meta.get("pushed_at")}
            self._save({k:v for k,v in result.items() if k != "jobs"})
            return result
        except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
            code = str(exc) if isinstance(exc, ValueError) and re.fullmatch(r"[A-Z0-9_]+", str(exc)) else "PUBLIC_SOURCE_UNAVAILABLE"
            result = {"source_id": "simplify", "status": "BLOCKED" if "RATE_LIMIT" in code else "FAILED", "jobs": [],
                      "counts": {"records_retrieved": None, "fresh_records": None}, "error_code": code, "checked_at": stamp,
                      "last_successful_at": previous.get("checked_at") if previous.get("status") == "SUCCESS" else previous.get("last_successful_at")}
            # Keep the completed revision/cache cursor on failure.
            self._save({**previous, "last_failure": result})
            return result

    def _save(self, value):
        with sqlite3.connect(self.path) as db:
            db.execute("INSERT INTO state VALUES('source',?) ON CONFLICT(id) DO UPDATE SET data=excluded.data", (json.dumps(value),))

    def _normalize(self, record, stamp, db):
        if not isinstance(record, dict) or not all(isinstance(record.get(k), str) and record[k].strip() for k in ("id", "company_name", "title", "url")):
            raise ValueError("INVALID_RECORD")
        if type(record.get("active")) is not bool or not isinstance(record.get("locations"), list):
            raise ValueError("INVALID_RECORD")
        original = urlsplit(record["url"])
        url = canonical_url(record["url"])
        post_id = None
        # The legacy Greenhouse embed's public token identifies a job, not a
        # credential. Preserve its identity without relaxing URL sanitization.
        if original.hostname in {"boards.greenhouse.io", "job-boards.greenhouse.io"} and original.path == "/embed/job_app":
            post_id = dict(parse_qsl(original.query)).get("token")
            if not post_id or not re.fullmatch(r"\d{1,30}", post_id):
                raise ValueError("INVALID_PUBLIC_JOB_ID")
            from .employer_sources import MAPPINGS
            mapping = MAPPINGS.get(company_key(record["company_name"]), {})
            if mapping.get("kind") == "greenhouse":
                url = f"https://job-boards.greenhouse.io/{mapping['board']}/jobs/{post_id}"
            else:
                # gh_jid is an allowed public requisition query parameter.
                url += "?gh_jid=" + post_id
        identity = record["id"]
        old = db.execute("SELECT first_seen,record_hash FROM listings WHERE id=?", (identity,)).fetchone()
        first_seen = old[0] if old else stamp
        record_hash = hashlib.sha256(json.dumps(record,sort_keys=True).encode()).hexdigest()
        db.execute("INSERT INTO listings VALUES(?,?,?) ON CONFLICT(id) DO UPDATE SET record_hash=excluded.record_hash", (identity,first_seen,record_hash))
        posted, updated = _date(record.get("date_posted")), _date(record.get("date_updated"))
        result = normalize_job({"title":record["title"], "url":url,"location":"; ".join(str(x) for x in record["locations"]),
                                "description":"", "active":record["active"],"posted_at":posted.isoformat() if posted else None,
                                "source_post_id":post_id,"requisition_id":post_id},
                               source="simplify_github", source_url=SOURCE_URL, company=record["company_name"])
        result.update(source_listing_id=identity,source_updated_at=updated.isoformat() if updated else None,
                      first_discovered_at=first_seen,new_since_previous=old is None,source_visible=record.get("is_visible"),
                      source_category=record.get("category"), eligibility_indicators=eligibility_indicators(record),
                      source_claimed_active=record["active"], verification_status="UNVERIFIED" if record["active"] else "SOURCE_CLOSED",
                      open_verified=False, employer_verification_required=True,
                      recommended_resume="ML_ORIENTED" if re.search(r"machine.learning|\bAI\b|\bML\b|\bNLP\b|\bLLM\b|data.scien",record["title"],re.I) else "SOFTWARE_ENGINEERING")
        return result
