"""Local-only parsing of scoped Gmail alerts and application responses.

Raw messages never go to retrieval/model providers. This module returns local
job records or minimal normalized events; callers store opaque references in
cloud workflow history. No send, modify, draft or attachment download exists.
"""
from __future__ import annotations

import base64
from datetime import datetime, timezone
from email.utils import parseaddr
import hashlib
from html.parser import HTMLParser
import json
import os
from pathlib import Path
import re
import threading
from uuid import uuid4

from .gmail_readonly import GmailReadOnly, OAuthSetupError
from .providers import html_text
from .v2_discovery import canonical_url, company_key, deduplicate, DiscoveryError, normalize_job, now


def message_fields(message):
    payload = message.get("payload") or {}
    headers = {str(row.get("name", "")).casefold(): str(row.get("value", "")) for row in payload.get("headers", []) if isinstance(row, dict)}
    plain, html = [], []
    def walk(part, depth=0):
        if depth > 12 or not isinstance(part, dict) or part.get("filename"):
            return
        encoded = (part.get("body") or {}).get("data")
        if isinstance(encoded, str) and len(encoded) <= 1_500_000:
            try:
                text = base64.urlsafe_b64decode(encoded + "=" * (-len(encoded) % 4)).decode("utf-8", errors="replace")
            except (ValueError, TypeError):
                text = ""
            if part.get("mimeType") == "text/plain":
                plain.append(text)
            elif part.get("mimeType") == "text/html":
                html.append(text)
        for child in part.get("parts", [])[:50]:
            walk(child, depth + 1)
    walk(payload)
    markup = "\n".join(html)
    text = "\n".join(plain) or html_text(markup)
    try:
        timestamp = datetime.fromtimestamp(int(message["internalDate"]) / 1000, timezone.utc).isoformat()
    except (KeyError, ValueError, OverflowError, OSError):
        timestamp = None
    return {"id": str(message.get("id", "")), "thread_id": message.get("threadId"),
            "timestamp": timestamp, "subject": headers.get("subject", ""),
            "sender": parseaddr(headers.get("from", ""))[1].casefold(), "text": text,
            "html": markup, "headers": headers}


class _AlertLinks(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.links, self.active, self.text = [], None, []
        self.hidden = 0

    def handle_starttag(self, tag, attrs):
        if tag in {"script", "style"}:
            self.hidden += 1
        if tag in {"br", "p", "div", "tr", "td", "li"}:
            self.text.append("\n")
        if tag == "a":
            self.active = {"url": dict(attrs).get("href", ""), "title_parts": [], "position": len("".join(self.text))}

    def handle_endtag(self, tag):
        if tag in {"script", "style"}:
            self.hidden = max(0, self.hidden - 1)
        if tag == "a" and self.active is not None:
            self.active["title"] = " ".join(self.active.pop("title_parts")).strip()
            self.links.append(self.active)
            self.active = None
        if tag in {"p", "div", "tr", "td", "li"}:
            self.text.append("\n")

    def handle_data(self, value):
        if not self.hidden:
            self.text.append(value)
            if self.active is not None:
                self.active["title_parts"].append(value.strip())


def _job_link(url):
    try:
        normalized = canonical_url(url)
    except DiscoveryError:
        return None
    if re.search(r"linkedin\.com/(?:comm/)?jobs/view/\d+|greenhouse\.io/.+/jobs/|jobs\.ashbyhq\.com/.+/.+|jobs\.(?:eu\.)?lever\.co/.+/.+|/careers/.+|/jobs/.+|/positions/\d+", normalized, re.I):
        return normalized
    return None


def parse_linkedin_alert(message):
    fields = message_fields(message)
    sender_domain = fields["sender"].rsplit("@", 1)[-1]
    if sender_domain != "linkedin.com" and not sender_domain.endswith(".linkedin.com"):
        return []
    parser = _AlertLinks()
    parser.feed(fields["html"])
    links, source_text = parser.links, "".join(parser.text)
    if not links:
        source_text = fields["text"]
        links = [{"url": hit.group(), "title": "", "position": hit.start()} for hit in re.finditer(r"https?://[^\s<>]+", source_text)]
    candidates = [({**link, "canonical": _job_link(link["url"])}) for link in links]
    candidates = [item for item in candidates if item["canonical"]]
    jobs = []
    seen = set()
    for index, item in enumerate(candidates):
        if item["canonical"] in seen:
            continue
        seen.add(item["canonical"])
        end = candidates[index + 1]["position"] if index + 1 < len(candidates) else len(source_text)
        after = source_text[item["position"]:end][:1500]
        before = source_text[max(0, item["position"] - 300):item["position"]]
        lines = [re.sub(r"\s+", " ", line).strip() for line in after.splitlines() if line.strip()]
        title = item["title"].strip()
        if not title or re.fullmatch(r"(?:view|see|apply|learn).{0,25}|https?://.*", title, re.I):
            preceding = [line.strip() for line in before.splitlines() if line.strip() and not line.strip().startswith("http")]
            title = preceding[-1] if preceding else "Job alert opportunity"
        lines = [line for line in lines if line != title and not line.startswith("http")
                 and not re.fullmatch(r"(?:view|see|apply|easy apply|promoted|actively recruiting).{0,30}", line, re.I)]
        company, location = None, None
        # Explicit labels are reliable; compact LinkedIn cards commonly use
        # title, company, location on consecutive lines. Unknowns stay explicit.
        for line in lines:
            if line.lower().startswith("company:"):
                company = line.split(":", 1)[1].strip()
            if line.lower().startswith("location:"):
                location = line.split(":", 1)[1].strip()
        if not company and lines:
            first = lines[0]
            if " · " in first or " • " in first:
                parts = re.split(r" [·•] ", first, maxsplit=1)
                company, location = parts[0], location or parts[1]
            elif len(first) <= 120 and not re.search(r"\b(?:jobs?|alert|unsubscribe|matching|posted|applicants?)\b", first, re.I):
                company = first
                if len(lines) > 1 and len(lines[1]) < 150:
                    location = location or lines[1]
        job = normalize_job({"title": title[:240], "company": company or "Unknown", "location": location or "Unknown",
                             "url": item["canonical"], "alert_timestamp": fields["timestamp"], "source_message_id": fields["id"]},
                            source="linkedin_alert", source_url=item["canonical"], message_id=fields["id"])
        job["extraction_status"] = "HEURISTIC_REVIEW_REQUIRED"
        jobs.append(job)
        if len(jobs) == 30:
            break
    return deduplicate(jobs)


def _classification(subject, text):
    # Strip quoted replies so a new rejection does not get an old interview label.
    current = re.split(r"\nOn .{5,200}wrote:|\n-{2,}\s*Original Message", text, maxsplit=1, flags=re.I)[0]
    current = "\n".join(line for line in current.splitlines() if not line.lstrip().startswith(">"))[:5000]
    for content in (subject, current):
        if re.search(r"not (?:be )?moving forward|not (?:been )?selected|regret to inform|other candidates|application.{0,30}unsuccessful|\brejection\b", content, re.I):
            return "REJECTION"
        if re.search(r"offer of employment|pleased to offer|employment offer|offer letter", content, re.I):
            return "OFFER"
        if re.search(r"interview|schedule.{0,30}(?:call|conversation)|invitation to.{0,20}(?:call|meet)", content, re.I):
            return "INTERVIEW"
        if re.search(r"referral (?:received|confirmed|submitted)|(?:have |has )?referred you|employee referral", content, re.I):
            return "REFERRAL_RESPONSE"
        if re.search(r"thank you for (?:applying|your application)|application (?:has been )?received|received your application|application confirmation", content, re.I):
            return "APPLICATION_CONFIRMATION"
    if re.search(r"recruiter|your application|your candidacy|hiring process|next steps", subject + "\n" + current, re.I):
        return "RECRUITER_RESPONSE"
    return "UNKNOWN"


def normalize_response(message, applications):
    fields = message_fields(message)
    event_type = _classification(fields["subject"], fields["text"])
    content = (fields["subject"] + "\n" + fields["text"]).casefold()
    matches = []
    for application in applications:
        job = application.get("job") or application
        app_id = application.get("application_id") or application.get("id")
        if not app_id:
            continue
        score, reasons = 0, []
        threads = set(application.get("thread_ids") or [])
        if application.get("thread_id"):
            threads.add(application["thread_id"])
        if fields["thread_id"] and fields["thread_id"] in threads:
            score += 100
            reasons.append("known_thread")
        company = str(job.get("company") or application.get("company") or "").casefold()
        company_match = bool(company and company != "unknown" and re.search(r"(?<![a-z0-9])" + re.escape(company) + r"(?![a-z0-9])", content))
        req = str(job.get("requisition_id") or "")
        if req and len(req) >= 3 and re.search(r"(?<![a-z0-9])" + re.escape(req.casefold()) + r"(?![a-z0-9])", content):
            score += 65
            reasons.append("requisition")
        title = str(job.get("title") or "").casefold()
        if title and len(title) > 5 and title in content:
            score += 30
            reasons.append("title")
        if company_match:
            score += 35
            reasons.append("company")
        contacts = application.get("known_contacts") or application.get("contacts") or []
        addresses = {str(contact.get("email", "")).casefold() for contact in contacts if isinstance(contact, dict)}
        if fields["sender"] and fields["sender"] in addresses:
            score += 30
            reasons.append("known_contact")
        if score:
            matches.append((score, application, reasons))
    matches.sort(key=lambda row: -row[0])
    best = matches[0] if matches else None
    tied = len(matches) > 1 and matches[1][0] == best[0]
    # Never automatically update an application from company-only/subject-only
    # matching. Strong evidence plus a unique match is required.
    corroborated = bool(best and ("known_thread" in best[2] or
                        ("company" in best[2] and any(reason in best[2] for reason in ("requisition", "title", "known_contact"))) or
                        ("requisition" in best[2] and "known_contact" in best[2])))
    matched = bool(best and best[0] >= 65 and corroborated and not tied and event_type != "UNKNOWN")
    app = best[1] if matched else {}
    job = app.get("job") or app
    identifier = "gmail-event-" + hashlib.sha256(fields["id"].encode()).hexdigest()[:24]
    return {"id": identifier, "message_id": fields["id"], "thread_id": fields["thread_id"],
            "type": event_type, "timestamp": fields["timestamp"], "source": "gmail-readonly", "mode": "LIVE",
            "application_id": (app.get("application_id") or app.get("id")) if matched else None,
            "run_id": app.get("run_id") if matched else None,
            "company_id": job.get("company_id") if matched else None,
            "requisition_id": job.get("requisition_id") if matched else None,
            "match_status": "MATCHED" if matched else "NEEDS_REVIEW",
            "match_reasons": best[2] if matched else [],
            "candidate_application_ids": [row[1].get("application_id") or row[1].get("id") for row in matches[:10]],
            "review_reason": None if matched else "ambiguous_or_insufficient_match",
            "classification_method": "LOCAL_HEURISTIC"}


class V2Mail:
    def __init__(self, data_dir, gmail=None):
        self.directory = Path(data_dir) / "v2-mail"
        self.directory.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self.gmail = gmail
        self.state_path = self.directory / "sync-state.json"

    def _client(self):
        if self.gmail is None:
            private = Path(__file__).resolve().parents[1] / ".local/private/gmail"
            self.gmail = GmailReadOnly(os.getenv("GMAIL_CLIENT_SECRET_PATH", str(private / "client_secret.json")),
                                      private_dir=private, token_file=os.getenv("GMAIL_TOKEN_PATH") or None)
        return self.gmail

    @staticmethod
    def _save(path, value):
        temp = path.parent / ("mail-" + uuid4().hex[:12] + ".tmp")
        temp.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")
        os.chmod(temp, 0o600)
        temp.replace(path)

    def _batch(self, purpose, max_messages, days):
        with self._lock:
            client = self._client()
            page = client.search_messages(purpose=purpose, max_messages=max_messages, days=days)
            documents, cached = [], 0
            for row in page["messages"]:
                path = self.directory / (hashlib.sha256(row["id"].encode()).hexdigest()[:24] + ".json")
                if path.exists():
                    message = json.loads(path.read_text(encoding="utf-8"))
                    cached += 1
                else:
                    message = client.get_message(row["id"], purpose=purpose)
                    if message.get("id") != row["id"]:
                        raise OAuthSetupError("MESSAGE_ID_MISMATCH")
                    self._save(path, message)
                documents.append(message)
            state = json.loads(self.state_path.read_text(encoding="utf-8")) if self.state_path.exists() else {}
            state[purpose] = {"last_poll_at": now(), "processed_message_ids": [row["id"] for row in page["messages"]],
                              "max_internal_date": max((int(item.get("internalDate") or 0) for item in documents), default=0)}
            self._save(self.state_path, state)
            return documents, {"source": "gmail-readonly", "mode": "LIVE", "purpose": purpose, "checked_at": now(),
                               "lookback_days": days, "message_limit": max_messages, "messages_found": len(documents),
                               "messages_fetched": len(documents) - cached, "cache_hits": cached,
                               "has_more": page["has_more"], "raw_messages_local_only": True,
                               "mailbox_mutations": 0, "model_calls": 0}

    def sync_alerts(self, max_messages=10, days=7):
        documents, metadata = self._batch("linkedin_alerts", max_messages, days)
        jobs = deduplicate([job for message in documents for job in parse_linkedin_alert(message)])
        metadata["opportunities_extracted"] = len(jobs)
        return {"jobs": jobs, "metadata": metadata}

    def sync_responses(self, applications, max_messages=5, days=7):
        documents, metadata = self._batch("application_responses", max_messages, days)
        unique = {}
        for message in documents:
            event = normalize_response(message, applications)
            unique[event["id"]] = event
        events = [event for event in unique.values() if event["match_status"] == "MATCHED"]
        review = [event for event in unique.values() if event["match_status"] != "MATCHED"]
        metadata.update(events_matched=len(events), events_for_review=len(review))
        return {"events": events, "review": review, "metadata": metadata}
