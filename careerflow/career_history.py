"""Local evidence review and user-confirmed historical application records."""
from datetime import datetime, timezone
import re
from .storage import digest
from .v2_discovery import DiscoveryError, canonical_url, company_key
from .v2_mail import message_fields


def _date(value):
    try:
        result = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return (result if result.tzinfo else result.replace(tzinfo=timezone.utc)).astimezone(timezone.utc)
    except (ValueError, TypeError, OverflowError):
        return None


def _url(value):
    if not value:
        return None
    try:
        return canonical_url(value)
    except (DiscoveryError, ValueError):
        return None


def _identifier(value):
    value = str(value or "").strip()
    return value if value and not value.casefold().startswith(("unverified-", "historical-unknown-")) else ""


class CareerHistory:
    def __init__(self, v2, mail, clock=None):
        self.v2, self.mail = v2, mail
        self.clock = clock or (lambda: datetime.now(timezone.utc))

    def suggestions(self, receipt_id):
        receipt = self.mail._receipt(receipt_id)
        if receipt["profile_id"] != "private" or receipt["purpose"] != "application_responses":
            raise ValueError("Choose a private application-response receipt")
        if not isinstance(receipt.get("raw"), dict):
            raise ValueError("The private receipt has no saved message")
        fields = message_fields(receipt["raw"])
        text = " ".join(str(fields.get(k) or "") for k in ("subject", "text", "body"))
        normalized = re.sub(r"[^a-z0-9]+", " ", text.casefold())
        urls = {_url(url.rstrip('.,)')) for url in re.findall(r'https?://[^\s<>"\x27]+', text + " " + fields.get("html", ""))}
        urls.discard(None)
        observed_at = _date(fields.get("timestamp"))
        suggestions=[]
        for run in self.v2.runs():
            if run.get("profile_id") != "private" or run.get("kind") != "opportunity":
                continue
            job = self.v2.job(run["job_id"])
            if job.get("mode") == "FIXTURE":
                continue
            points, reasons = 0, []
            prior = self.v2._mail_application(run)
            if fields.get("thread_id") and fields["thread_id"] in prior.get("thread_ids", []):
                points+=8; reasons.append("Existing application thread")
            req = _identifier(job.get("requisition_id"))
            if len(req)>=3 and re.search(r"(?<!\w)"+re.escape(req)+r"(?!\w)",text,re.I):
                points+=6; reasons.append("Exact requisition identifier")
            if job.get("application_url") and _url(job["application_url"]) in urls:
                points+=8; reasons.append("Exact employer application URL")
            company=re.sub(r"[^a-z0-9]+"," ",str(job.get("company") or "").casefold()).strip()
            if company and re.search(r"\b"+re.escape(company)+r"\b",normalized):
                points+=2; reasons.append("Employer name")
            words={x for x in re.findall(r"\b[a-z]{3,}\b",job.get("title","").casefold()) if x not in {"the","and"}}
            if len(words)>=2 and all(re.search(r"\b"+re.escape(x)+r"\b",normalized) for x in words):
                points+=3; reasons.append("Complete role-title terms")
            # Only a previously verified, company-scoped contact supplied by
            # the domain service is a matching signal. Names never match here.
            known = {str(c.get("email") or "").casefold() for c in prior.get("known_contacts", [])
                     if isinstance(c, dict) and c.get("verified") is True}
            if fields.get("sender") and fields["sender"] in known:
                points+=3; reasons.append("Previously verified professional contact")
            applied_at = _date(prior.get("applied_at"))
            if points and observed_at and applied_at and 0 <= (observed_at-applied_at).total_seconds() <= 30*86400:
                points+=1; reasons.append("Within 30 days after recorded application")
            if points>=5:
                suggestions.append({"run_id":run["id"],"job_id":job["id"],"company":job["company"],"title":job["title"],
                                    "matching_score":points,"reasons":reasons,"status":"PROPOSED_ASSOCIATION","requires_confirmation":True})
        suggestions.sort(key=lambda x:(-x["matching_score"],x["run_id"]))
        return {"receipt_id":receipt_id,"suggestions":suggestions[:5],"automatic_confirmation":False,
                "scope":"Matching signals only; no application or relationship is inferred from a name alone."}

    def confirmed(self):
        with self.v2.store.connect() as db:
            return [h for h in self.v2.store.all(db,"history") if h.get("candidate_id")=="private"]

    def confirm(self, body):
        if body.get("confirmed") is not True:
            raise ValueError("Explicitly confirm that this historical application actually occurred")
        company_name=str(body.get("company") or "").strip()
        company=company_key(company_name)
        title=str(body.get("title") or "").strip()
        if company in {"unknown", "none", "null"} or len(company_name)>160 or not title or len(title)>240:
            raise ValueError("Company and role title are required")
        at = _date(body.get("applied_at"))
        if at is None:
            raise ValueError("Supply the actual application date") from None
        if at>self.clock() or at.year<1990:
            raise ValueError("A historical application cannot have a future or invalid date")
        url=str(body.get("application_url") or "").strip()
        normalized_url = _url(url)
        if url and (not normalized_url or not normalized_url.startswith("https://")):
            raise ValueError("Use a public HTTPS employer URL")
        req=_identifier(body.get("requisition_id"))
        if len(req)>160:
            raise ValueError("Requisition identifier is too long")
        job_id=body.get("job_id")
        if job_id:
            job=self.v2.job(job_id)
            if job["company_id"]!=company or job.get("mode")=="FIXTURE":
                raise ValueError("The selected job must belong to the confirmed real employer")
            if title.casefold()!=str(job.get("title", "")).casefold() or (req and req.casefold()!=_identifier(job.get("requisition_id")).casefold()):
                raise ValueError("Role and requisition must match the selected job")
            req=_identifier(job.get("requisition_id"))
            normalized_url = normalized_url or _url(job.get("application_url"))
        receipt_id=body.get("receipt_id")
        if receipt_id:
            receipt=self.mail._receipt(receipt_id)
            if receipt.get("profile_id")!="private" or receipt.get("purpose")!="application_responses":
                raise ValueError("Choose a private application-response receipt")
        key={"company":company,"role":title.casefold(),"day":at.date().isoformat(),"requisition":req.casefold(),"url":normalized_url}
        identity="historical-"+digest(key)[:28]
        with self.v2._lock, self.v2.store.transaction() as db:
            existing=self.v2.store.get(db,"history",identity)
            if existing:
                return {"record":existing,"duplicate":True,"history_complete":False}
            # Avoid double-counting an application already recorded by the
            # current product. A missing requisition never proves equivalence.
            existing_history=self.v2.store.all(db,"history") + [
                {**row,"candidate_id":"private"} for row in self.v2.profile("private").get("existing_applications", [])]
            for old in existing_history:
                if old.get("candidate_id")!="private":
                    continue
                old_date=_date(old.get("applied_at"))
                same_employer=company_key(old.get("company_id"))==company
                same_req=bool(req and _identifier(old.get("requisition_id")).casefold()==req.casefold())
                same_url=bool(normalized_url and _url(old.get("application_url"))==normalized_url)
                if receipt_id and old.get("receipt_id")==receipt_id and not (same_employer and old_date and old_date.date()==at.date() and (same_req or same_url or str(old.get("title", "")).casefold()==title.casefold())):
                    raise ValueError("This receipt already supports a different confirmed application")
                if same_employer and old_date and old_date.date()==at.date() and (same_req or same_url or (receipt_id and old.get("receipt_id")==receipt_id)):
                    return {"record":old,"duplicate":True,"history_complete":False}
            value={"id":identity,"candidate_id":"private","company_id":company,"company":company_name,"title":title,
                   "job_id":job_id,"requisition_id":req or "historical-unknown-"+digest(key)[:16],"applied_at":at.isoformat(),
                   "status":"APPLIED","mode":"MANUAL","source":"USER_CONFIRMED_HISTORY","confirmation_recorded_at":self.clock().isoformat(),
                   "application_url":normalized_url,"receipt_id":receipt_id,"history_complete":False}
            self.v2.store.put(db,"history",identity,value)
            self.v2._audit(db,identity,"historical_application_confirmed",{"company_id":company,"source":"USER_CONFIRMED_HISTORY"})
        return {"record":value,"duplicate":False,"history_complete":False}
