"""Autonomous acquisition, filtering and employer verification (new V4 history).

Private evidence is used only for local ranking. Every provider operation is
an activity; cloud history contains opaque references and aggregate counters.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import copy
import hashlib
import json
import re
import time
from uuid import uuid4

from .v2_discovery import deduplicate, canonical_url
from .v3_discovery import V3DiscoveryService, deterministic_fit, _date, _stamp, _hash, US_LOCATION, OUTSIDE_US

STAGES = ("plan", "source", "rank", "verify", "finalize")
ROLE = re.compile(r"\b(?:software|backend|back.end|full.stack|front.end|frontend|mobile|ios|android|machine.learning|applied.ai|forward.deployed|data|platform|infrastructure|customer|integration|ai|ml|nlp|llm)\b.{0,35}\b(?:engineer|developer)\b|\b(?:engineer|developer)\b.{0,30}\b(?:software|backend|platform|data|ai|ml)\b", re.I)
RESTRICTIONS = {
    "CITIZENSHIP_REVIEW": r"\b(?:citizen(?:ship)?|U\.S\. person)\b",
    "CLEARANCE_REVIEW": r"\b(?:security clearance|top secret|TS/SCI|clearance required)\b",
    "SPONSORSHIP_REVIEW": r"\b(?:sponsor(?:ship)?|work authorization|authorized to work|visa)\b",
    "GRADUATION_REVIEW": r"\b(?:graduat(?:e|ion|ing).{0,60}(?:20\d\d|within|between)|class of 20\d\d|currently enrolled)\b",
}


def rank_opportunity(job, profile, now=None, *, preliminary=False):
    now = now or datetime.now(timezone.utc)
    value = deterministic_fit(job, profile, now)
    title = str(job.get("title") or "")
    full = str(job.get("description") or "")
    # Country fields are stronger evidence than ambiguous state/country tokens
    # in display strings ("Toronto, ON, CA" is not California).
    country_values = []
    for field in ("country", "country_code", "countryCode", "source_country", "countries", "source_countries"):
        raw = job.get(field)
        country_values.extend(raw if isinstance(raw, list) else [raw] if raw else [])
    country_names = []
    for raw in country_values:
        if isinstance(raw, dict):
            raw = raw.get("code") or raw.get("name") or raw.get("value")
        if isinstance(raw, str) and raw.strip().casefold() not in {"unknown", "unspecified", "global", "worldwide"}:
            country_names.append(raw.strip().casefold().replace(".", ""))
    us_names = {"us", "usa", "united states", "united states of america"}
    country_us = any(c in us_names for c in country_names)
    country_foreign = any(c not in us_names for c in country_names)
    location = str(job.get("location") or "")
    foreign = re.compile(OUTSIDE_US.pattern + r"|\b(?:england|scotland|wales|denmark|aarhus|copenhagen|sweden|stockholm|norway|oslo|finland|helsinki|switzerland|zurich|austria|vienna|belgium|brussels|luxembourg|italy|milan|rome|czechia|czech republic|prague|romania|bucharest|hungary|budapest|greece|athens|pakistan|lahore|islamabad|bangladesh|dhaka|south korea|seoul|taiwan|taipei|hong kong|philippines|manila|indonesia|jakarta|malaysia|kuala lumpur|thailand|bangkok|vietnam|hanoi|new zealand|auckland|south africa|cape town|nigeria|lagos|kenya|nairobi|egypt|cairo|united arab emirates|dubai|saudi arabia|riyadh|turkey|istanbul|argentina|buenos aires|chile|santiago|colombia|bogota|costa rica|san jose costa rica|puerto rico|ontario|quebec|british columbia|alberta|ottawa|waterloo|kitchener|calgary|edmonton|winnipeg|europe|emea|apac|latam)\b|,\s*(?:ON|BC|QC|AB|MB|SK|NS|NB|NL|PE)\s*(?:,\s*(?:CA|CAN))?(?:\s|$|[;)])", re.I)
    explicit_us = re.compile(r"\b(?:united states|usa|u\.?s\.?)\b|\b(?:san francisco|new york|seattle|bellevue|menlo park|san jose|palo alto|mountain view|austin|boston|chicago|los angeles|sunnyvale|redwood city)\b", re.I)
    pieces = re.split(r"[;|\n]|\s+(?:or|and)\s+|\s*/\s*", location)
    text_us = text_foreign = False
    for piece in pieces:
        outside = bool(foreign.search(piece))
        text_foreign |= outside
        text_us |= bool(US_LOCATION.search(piece)) and (not outside or bool(explicit_us.search(piece)))
    mixed_location = country_us and country_foreign or (not country_names and text_us and text_foreign)
    country_conflict = bool(country_names and (country_us and not country_foreign and text_foreign and not text_us or country_foreign and not country_us and text_us and not text_foreign))
    old_location = value["location_fit"]
    if country_conflict:
        location_fit = "UNKNOWN"
    elif country_names:
        location_fit = "US" if country_us else "OUTSIDE_US"
    elif text_us:
        location_fit = "US"
    elif text_foreign:
        location_fit = "OUTSIDE_US"
    else:
        location_fit = "REMOTE_UNSPECIFIED" if "remote" in location.casefold() else "UNKNOWN"
    value["location_fit"] = location_fit
    value["score"] = max(0, min(100, value["score"] - (10 if old_location == "US" else 0) + (10 if location_fit == "US" else 0)))
    value["reasons"] = [r for r in value["reasons"] if not r.startswith("The posting lists a U.S. location")]
    if location_fit == "US":
        value["reasons"].append("The posting includes a U.S. location option; relocation remains a manual decision.")
    # The first pass must allow sparse source listings to reach full-JD fetch.
    reasons = [r for r in value["filter_reasons"] if not r.startswith(("Title is outside", "Listed location is outside"))]
    if location_fit == "OUTSIDE_US":
        reasons.append("Listed location is outside the current U.S. search scope.")
    if not ROLE.search(title):
        reasons.append("Title is outside the requested engineering role families.")
    if preliminary:
        reasons = [r for r in reasons if not r.startswith("No verified candidate evidence")]
    if value.get("minimum_years") is not None and value["minimum_years"] > 4:
        reasons.append("Explicit minimum exceeds the requested zero-to-four-year search band.")
    if re.search(r"\b(?:senior|lead|iii|iv|v)\b", title, re.I) and value.get("minimum_years") is None:
        reasons.append("Senior title has no evidence of compatibility with the requested experience band.")
    flags = sorted({key for key, pattern in RESTRICTIONS.items() if re.search(pattern, full, re.I)} |
                   set(job.get("eligibility_flags") or []))
    if mixed_location:
        flags.append("US_OPTION_IN_MULTICOUNTRY_POSTING")
    if country_conflict:
        flags.append("SOURCE_COUNTRY_LOCATION_CONFLICT")
    # Generic Python/API overlap cannot establish specialist practice. Preserve
    # these verified jobs for review when no verified fact supports the domain.
    # Sparse listings still reach employer verification before this gate applies.
    specialist_review = []
    if not preliminary and len(full.strip()) >= 300:
        domain_patterns = {
            "HARDWARE": r"\b(?:hardware|electrical|electronics|FPGA|PCB|soldering|crimping|LiDAR|RADAR|mechatronic)\b",
            "ROBOTICS": r"\b(?:robotics|robots?|autonomy|autonomous vehicles?|ROS2?|Jetson|JetPack)\b",
            "EMBEDDED": r"\b(?:embedded|firmware|microcontrollers?|RTOS|device drivers?|bare.metal)\b",
            "MOBILE": r"\b(?:Android|iOS|mobile|Kotlin|Swift|React Native|Flutter)\b",
            "MACHINE_LEARNING": r"\b(?:machine.learning|applied.ai|ML|NLP|PyTorch|TensorFlow|scikit.learn|model.training|fine.tun(?:ing|ed)|embeddings?|recommender|deep.learning)\b",
        }
        # Only clear qualification lines augment the role title; optional
        # experience and incidental technology mentions do not create a gate.
        qualification_lines = []
        optional_section = False
        for line in full.splitlines():
            if re.search(r"nice.to.have|preferred (?:experience|qualifications)|bonus(?: qualifications)?\s*:", line, re.I):
                optional_section = True
            if re.search(r"^(?:minimum|required|basic) (?:qualifications|requirements)", line.strip(), re.I):
                optional_section = False
            if optional_section or re.search(r"preferred|nice.to.have|bonus", line, re.I):
                continue
            if re.search(r"\b(?:must|require[ds]?|strong|hands.on|direct|prior experience|you have|experience (?:with|in)|years?.{0,20}experience)\b", line, re.I):
                qualification_lines.append(line)
        qualification_text = "\n".join(qualification_lines)
        evidence = [ev for ev in profile.get("evidence", []) if ev.get("verified") is True]
        for domain, pattern in domain_patterns.items():
            title_pattern = pattern
            if domain == "MOBILE":
                title_pattern = r"\b(?:Android|iOS|mobile)\b"
            if domain == "MACHINE_LEARNING":
                title_pattern = r"\b(?:machine.learning|applied.ai|ML|NLP)\b.{0,25}\b(?:engineer|scientist)\b"
            required = bool(re.search(title_pattern, title, re.I))
            if domain not in {"MOBILE", "MACHINE_LEARNING"}:
                required |= bool(re.search(pattern, qualification_text, re.I))
            if required and not any(re.search(pattern, " ".join([str(ev.get("claim", "")), *map(str, ev.get("skills", []))]), re.I) for ev in evidence):
                specialist_review.append(domain)
                flags.append(domain + "_EVIDENCE_REVIEW")
                value["gaps"].append("Specialist " + domain.lower().replace("_", " ") + " requirements need evidence review; generic programming overlap is insufficient.")
    if value["location_fit"] != "US":
        flags.append("US_LOCATION_REVIEW")
    posted = _date(job.get("posted_at"))
    age_hours = (now-posted).total_seconds()/3600 if posted else None
    future_date = age_hours is not None and age_hours < 0
    freshness = "FUTURE_DATE_REVIEW" if future_date else "LAST_48_HOURS" if age_hours is not None and age_hours <= 48 else "DAY_2" if age_hours is not None and age_hours < 72 else "OLDER" if posted else "DATE_UNKNOWN"
    if future_date:
        flags.append("POSTING_DATE_REVIEW")
    score = value["score"]
    if preliminary and len(full.strip()) < 300 and ROLE.search(title):
        score = max(score, 45 if value["location_fit"] == "US" else 35)
    value.update(filter_reasons=list(dict.fromkeys(reasons)), eligibility_flags=sorted(set(flags)),
                 freshness=freshness, posted_at=job.get("posted_at"), score=score,
                 ranking_score=score+(8 if freshness == "LAST_48_HOURS" else 4 if freshness == "DAY_2" else 0),
                 resume_track="ML_APPLIED_AI" if re.search(r"\b(?:ML|AI|machine learning|NLP|LLM)\b", title, re.I) else "SOFTWARE_ENGINEERING",
                 specialist_domain_review=specialist_review,
                 requires_human_review=bool(flags or value["review_required"]),
                 preliminary_candidate=not reasons and score >= 35,
                 shortlist_candidate=not reasons and not specialist_review and score >= 65 and value["location_fit"] == "US" and bool(value["evidence_ids"]))
    return value


class AutonomousDiscoveryService(V3DiscoveryService):
    """Separate store and definitions; reuses only V3's storage primitives."""
    def __init__(self, v2, employers, simplify, legacy_discovery, data_dir=None, clock=None):
        super().__init__(v2, data_dir or v2.data_dir / "autonomous-discovery", source=employers, clock=clock)
        self.employers, self.simplify, self.legacy = employers, simplify, legacy_discovery

    def create_batch(self, company_ids=None, *, include_simplify=True, include_existing=True,
                     profile_id="private", verify_limit=30, shortlist_limit=10, per_company_limit=200):
        known = {c["id"] for c in self.v2.discovery.watchlist()}
        ids = list(dict.fromkeys(company_ids if company_ids is not None else sorted(known)))
        if not set(ids) <= known or len(ids) > 30:
            raise ValueError("Choose only the existing thirty-company watchlist")
        if type(verify_limit) is not int or not 1 <= verify_limit <= 50 or type(shortlist_limit) is not int or not 1 <= shortlist_limit <= 10:
            raise ValueError("Bound verification to 1–50 jobs and the shortlist to 1–10")
        if type(per_company_limit) is not int or not 1 <= per_company_limit <= 200:
            raise ValueError("Bound each employer to at most 200 normalized records")
        if type(include_simplify) is not bool or type(include_existing) is not bool or not (ids or include_simplify or include_existing):
            raise ValueError("Choose explicit bounded discovery sources")
        identity = uuid4().hex
        value = {"id": identity, "workflow_id": "cf-v4-discovery-"+identity, "status": "CREATED",
                 "created_at": _stamp(self.clock), "profile_id": profile_id, "profile": self.v2.profile(profile_id),
                 "source_unit_ids": [], "verify_limit": verify_limit, "shortlist_limit": shortlist_limit,
                 "per_company_limit": per_company_limit, "counts": {}, "source_mode": "AUTONOMOUS_LIVE_ACQUISITION",
                 "protocol_version": 4, "shortlist_origin": "AUTOMATIC_DETERMINISTIC_RANKING"}
        sources = [("company", cid) for cid in ids]
        if include_simplify:
            sources.append(("simplify", "simplify"))
        if include_existing:
            sources.append(("existing", "local-alerts-manual-startups"))
        with self._db() as db:
            for kind, cid in sources:
                uid = uuid4().hex
                unit = {"id": uid, "batch_id": identity, "kind": "source", "source_kind": kind, "source_id": cid}
                value["source_unit_ids"].append(uid)
                db.execute("INSERT INTO units VALUES(?,?,?,?)", (uid, identity, "source", json.dumps(unit)))
            db.execute("INSERT INTO batches VALUES(?,?,?,?)", (identity, value["workflow_id"], "CREATED", json.dumps(value)))
        return self.batch(identity)

    def create_rerank(self, batch_id):
        previous=self._load("batches",batch_id)
        if previous["status"] not in {"COMPLETE","PARTIAL"}:
            raise ValueError("Wait for the source batch to finish before reranking its saved evidence")
        sources=self._stage_results(batch_id,"source")
        result=self.create_batch([s["source_id"] for s in sources if s["source_kind"]=="company"],
            include_simplify=any(s["source_kind"]=="simplify" for s in sources),
            include_existing=any(s["source_kind"]=="existing" for s in sources),
            profile_id=previous["profile_id"],verify_limit=previous["verify_limit"],
            shortlist_limit=previous["shortlist_limit"],per_company_limit=previous["per_company_limit"])
        value=self._load("batches",result["id"])
        value.update(reuse_batch_id=batch_id,source_mode="SAVED_EVIDENCE_RERANK",provider_calls_allowed=False)
        self._save_batch(value)
        return self.batch(result["id"])

    def _stage_results(self, batch_id, stage):
        with self._db() as db:
            rows = db.execute("SELECT s.unit_id,s.error_code,a.data FROM stages s JOIN artifacts a ON a.ref=s.result_ref WHERE s.batch_id=? AND s.stage=? ORDER BY s.rowid", (batch_id, stage)).fetchall()
        return [{**json.loads(r["data"]), "unit_id": r["unit_id"], "activity_error": r["error_code"]} for r in rows]

    def _existing_candidates(self):
        allowed = {"linkedin_alert", "gmail", "gmail_alert", "manual_text", "manual_url", "firecrawl", "nasiko", "startup_search"}
        jobs = []
        for job in self.v2.jobs():
            if job.get("mode") == "FIXTURE":
                continue
            provenance = job.get("provenance", [])
            if job.get("provider") in allowed or any(p.get("source") in allowed or p.get("source_message_id") for p in provenance):
                jobs.append(job)
        return {"status": "COMPLETE", "source_id": "local-alerts-manual-startups", "jobs": jobs,
                "counts": {"records_retrieved": len(jobs), "network_calls": 0}, "mode": "LOCAL_EXISTING_CANDIDATES"}

    def _import(self, job):
        # Only provider-verified current records may supersede availability.
        if self._is_verified(job) or job.get("verification_status") == "CLOSED" and self.employers.is_verified(job, allow_closed=True):
            return self.v2.import_job(job)
        return self.legacy._import_strongest(job)

    def _is_verified(self, job):
        return self.employers.is_verified(job)

    def eligible_for_shortlist(self, job, profile):
        return self._is_verified(job) and rank_opportunity(job,profile,self.clock())["shortlist_candidate"]

    def _execute(self, batch, stage, unit):
        if stage == "plan":
            return {"status": "PLANNED", "unit_ids": batch["source_unit_ids"]}
        if stage == "source":
            if batch.get("reuse_batch_id"):
                previous=next(s for s in self._stage_results(batch["reuse_batch_id"],"source")
                              if s["source_id"]==unit["source_id"] and s["source_kind"]==unit["source_kind"])
                return {**previous,"reused_source_artifact":True,"original_batch_id":batch["reuse_batch_id"],"new_provider_calls":0}
            if unit["source_kind"] == "company":
                result = self.employers.acquire(unit["source_id"], limit=batch["per_company_limit"], max_pages=2)
            elif unit["source_kind"] == "simplify":
                result = self.simplify.fetch()
            else:
                result = self._existing_candidates()
            return {**result, "source_id": unit["source_id"], "source_kind": unit["source_kind"]}
        if stage == "rank":
            source_results = self._stage_results(batch["id"], "source")
            raw = [copy.deepcopy(j) for source in source_results for j in source.get("jobs", [])]
            for job in raw:
                job.setdefault("id", "source-"+_hash(job)[:24])
            unique = deduplicate(raw)
            ranked, rejected = [], []
            for job in unique:
                fit = rank_opportunity(job, batch["profile"], self.clock(), preliminary=True)
                (ranked if fit["preliminary_candidate"] else rejected).append((fit, job))
            ranked.sort(key=lambda pair: (-pair[0]["ranking_score"], pair[1].get("canonical_url") or pair[1]["id"]))
            chosen = ranked[:batch["verify_limit"]]
            ids = []
            with self._db() as db:
                for fit, job in chosen:
                    uid = hashlib.sha256((batch["id"]+self._identity(job)).encode()).hexdigest()[:32]
                    value = {"id": uid, "batch_id": batch["id"], "kind": "verify", "job": job, "preliminary": fit}
                    db.execute("INSERT OR IGNORE INTO units VALUES(?,?,?,?)", (uid, batch["id"], "verify", json.dumps(value)))
                    ids.append(uid)
            # Every normalized source record stays in this unified local batch
            # catalog. Only verified/promising records enter preparation jobs.
            return {"status": "RANKED", "unit_ids": ids, "normalized_records": unique,
                    "rejected": [{"source_id": j["id"], "reasons": f["filter_reasons"]} for f,j in rejected],
                    "counts": {"acquired_records": len(raw), "normalized_unique": len(unique), "duplicates_removed": len(raw)-len(unique),
                               "closed_removed": sum(f["closed"] for f,j in rejected),
                               "unsuitable_filtered": sum(not f["closed"] for f,j in rejected),
                               "broad_candidates": len(ranked), "verification_selected": len(chosen), "verification_deferred": max(0,len(ranked)-len(chosen))}}
        if stage == "verify":
            original = unit["job"]
            if batch.get("reuse_batch_id"):
                previous=next((r for r in self._stage_results(batch["reuse_batch_id"],"verify")
                               if r.get("job") and self._identity(r["job"])==self._identity(original)),None)
                current=copy.deepcopy(previous["job"]) if previous else {**original,"open_verified":False,
                    "verification_status":"UNVERIFIED","verification_reason":"NO_SAVED_VERIFICATION_NO_NETWORK_RERANK"}
            else:
                current = self.employers.verify(copy.deepcopy(original))
            fit = rank_opportunity(current, batch["profile"], self.clock())
            verified = self._is_verified(current)
            stored = self._import(current)
            identity = self._identity(stored)
            with self._db() as db:
                previous = db.execute("SELECT * FROM catalog WHERE identity=?", (identity,)).fetchone()
                first = previous["first_seen"] if previous else _stamp(self.clock)
                db.execute("INSERT INTO catalog VALUES(?,?,?,?,?) ON CONFLICT(identity) DO UPDATE SET job_id=excluded.job_id,last_seen=excluded.last_seen",
                           (identity, stored["id"], first, _stamp(self.clock), batch["id"]))
            status = "CLOSED" if fit["closed"] else "FILTERED" if fit["filter_reasons"] else "SHORTLIST_CANDIDATE" if verified and fit["shortlist_candidate"] else "REVIEW" if verified else "UNVERIFIED"
            return {"status": status, "job_id": stored["id"], "job": current, **fit, "verified_full_description": verified,
                    "first_discovered_at": first, "new_since_previous": previous is None,
                    "source_origin": original.get("provider"), "source_listing_id": original.get("source_listing_id")}
        if stage == "finalize":
            sources, records = self._stage_results(batch["id"], "source"), self._stage_results(batch["id"], "verify")
            ranking = self._stage_results(batch["id"], "rank")
            selected = sorted([r for r in records if r["status"] == "SHORTLIST_CANDIDATE"], key=lambda r: (-r["ranking_score"], r["job_id"]))[:batch["shortlist_limit"]]
            selected_ids = {r["job_id"] for r in selected}
            for row in records:
                row["shortlisted"] = row.get("job_id") in selected_ids
            companies = [s for s in sources if s["source_kind"] == "company"]
            ok = {"SUCCESS", "COMPLETE", "OK"}
            counts = {**(ranking[0].get("counts",{}) if ranking else {}),
                      "companies_attempted": len(companies), "companies_succeeded": sum(s["status"] in ok for s in companies),
                      "companies_partial": sum(s["status"] == "PARTIAL" for s in companies),
                      "companies_blocked": sum(s["status"] in {"BLOCKED","UNKNOWN"} for s in companies),
                      "companies_failed": sum(s["status"] == "FAILED" for s in companies),
                      "companies_unsupported": sum(s["status"] == "UNSUPPORTED" for s in companies),
                      "employer_verified": sum(bool(r.get("verified_full_description")) for r in records),
                      "verification_failed": sum(bool(r.get("activity_error")) for r in records),
                      "ranking_failed": not ranking or bool(ranking[0].get("activity_error")),
                      "automatically_shortlisted": len(selected), "model_calls": 0}
            complete = all(s["status"] in ok for s in sources) and not counts["verification_failed"] and not counts["ranking_failed"]
            batch.update(status="COMPLETE" if complete else "PARTIAL", counts=counts, jobs=records,
                         completed_at=_stamp(self.clock))
            self._save_batch(batch)
            return {"status": batch["status"], "counts": counts}
        raise ValueError("Unknown autonomous discovery stage")

    def run_activity(self, batch_id, stage, unit_id=None):
        if stage not in STAGES:
            raise ValueError("Unknown autonomous discovery stage")
        unit_id = unit_id or ""
        start, stamp = time.perf_counter(), _stamp(self.clock)
        with self._lock:
            batch = self._load("batches", batch_id)
            unit = self._load("units", unit_id) if unit_id else None
            if unit and (unit["batch_id"] != batch_id or unit["kind"] != stage):
                raise ValueError("Activity unit belongs to a different batch or stage")
            with self._db() as db:
                old = db.execute("SELECT * FROM stages WHERE batch_id=? AND stage=? AND unit_id=?", (batch_id,stage,unit_id)).fetchone()
                if old and old["result_ref"]:
                    data = json.loads(db.execute("SELECT data FROM artifacts WHERE ref=?", (old["result_ref"],)).fetchone()[0])
                    result = self._envelope(batch_id,unit_id,data,old["result_ref"],old["error_code"])
                    self._audit(db,batch_id,stage,unit_id,stamp,start,result,True)
                    return result
                unresolved = bool(old and old["state"] == "IN_FLIGHT" and stage in {"source","verify"})
                db.execute("INSERT OR IGNORE INTO stages VALUES(?,?,?,?,?,?)", (batch_id,stage,unit_id,"IN_FLIGHT",None,None))
            error = None
            try:
                if unresolved:
                    raise RuntimeError("Source activity interrupted before its outcome was committed")
                data = self._execute(batch,stage,unit)
            except Exception:
                error = "RETRIEVAL_OUTCOME_UNRESOLVED" if unresolved else "DISCOVERY_ACTIVITY_FAILED"
                data = {"status":"BLOCKED", "unit_ids":[], "source_id":(unit or {}).get("source_id"),
                        "source_kind":(unit or {}).get("source_kind"), "jobs":[]}
            ref = "auto-"+uuid4().hex
            result = self._envelope(batch_id,unit_id,data,ref,error)
            with self._db() as db:
                db.execute("INSERT INTO artifacts VALUES(?,?)", (ref,json.dumps(data)))
                db.execute("UPDATE stages SET state=?,result_ref=?,error_code=? WHERE batch_id=? AND stage=? AND unit_id=?",
                           ("FAILED" if error else "COMPLETE",ref,error,batch_id,stage,unit_id))
                self._audit(db,batch_id,stage,unit_id,stamp,start,result,False)
            return result

    def batch(self, batch_id):
        value = self._load("batches",batch_id)
        value.pop("profile",None)
        value["sources"] = [{k:v for k,v in r.items() if k != "jobs"} for r in self._stage_results(batch_id,"source")]
        value["jobs"] = [{k:v for k,v in r.items() if k != "job"} for r in self._stage_results(batch_id,"verify")]
        return value

    def batches(self):
        with self._db() as db:
            ids = [r[0] for r in db.execute("SELECT id FROM batches ORDER BY rowid DESC")]
        return [{k:v for k,v in self.batch(identity).items() if k not in {"jobs"}} for identity in ids]

    def shortlist(self, batch_id):
        return [{**row,"job":self.v2.job(row["job_id"]),"shortlist_origin":"AUTOMATIC_DETERMINISTIC_RANKING"} for row in self._load("batches",batch_id).get("jobs",[]) if row.get("shortlisted")]
