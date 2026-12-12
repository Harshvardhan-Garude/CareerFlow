# CareerFlow V3 status — December 11, 2026 Pacific

V3 is post-submission development on `codex/careerflow-v3`. The GitHub default remains `codex/careerflow-v2`; the recorded commit `021ecae` is preserved by `careerflow-hackathon-v2-2026-12-11`. The user confirmed the hackathon entry links directly to the repository, so changing its default branch makes that link expose V2. No separate video URL was supplied for independent upload verification.

## Latest autonomous and referral checkpoint

The newer [autonomous results](AUTONOMOUS_RESULTS.md) supersede the initial shortlist limitations below: all 30 companies attempted, ten automatically ranked U.S. jobs, persistent Simplify ingestion, actual bounded Hunter use, sourced Relate contact ranking, manual-confirmation referral lifecycles and a new native restart/timeout/duplicate-event proof. Read [the latest handoff](HANDOFF.md) and [verification](VERIFICATION.md) before resuming work. The earlier private materials, ledger and original V2 submission remain preserved.

Coverage is seven successful bounded checks, nine partial, eight blocked, three failed and three unsupported. The original sweep verified 30 full employer descriptions; reranking reused saved evidence without provider calls and selected ten verified opportunities. The new Snowflake and Pinterest preparations finished all seven stages with fits 84 and 78 and distinct one-page PDFs. Both require policy/history review. All five private prepared opportunities are retained; nothing was sent or submitted.

Current global OpenAI accounting is **43 attempts / $0.110305**, zero outstanding or unresolved; this increment added nine attempts / $0.024350. Hunter used **three credits, balance 50 → 47**, with three ACCEPT_ALL results and no deliverability guarantee. Direct Firecrawl's discovery-only journal is 29 reserved, 24 completed, five unresolved; other research/preparation retrieval is outside that count. Scheduled discovery stays disabled. See the latest verification section for test counts; the 470-test checkpoint below is historical.

## Earlier working-product checkpoint (preserved)

- Daily dashboard `/v3`, private local view, and separate read-only synthetic `/v3?mode=demo` projection.
- Eight curated, full-description employer postings processed by native V3 discovery; four ATS employers checked upstream, only one of the original 30-company watchlist.
- Three exact-packet-approved private preparations, each using eight relevant facts retrieved through Relate. Fit scores: Ramp Identity 74, Ramp AI Spend 83, Palantir FDE 78. All seven preparation stages completed; strategies remain NEEDS_REVIEW because policy/history uncertainty still needs the user's review.
- Six local unsent outreach drafts. Public contacts are sourced proposals, not assumed relationships; Palantir drafts remain unaddressed.
- Two companies' public research imported; actual hosted Nasiko careers research consumed with session/trace provenance. Numeric quota and required-referral claims remain UNKNOWN.
- Incremental read-only mail workflows and explicit ambiguous-match review. New counters separate cached receipts from new parsing/imports.
- Disabled daily workflow, 10:00 Pacific configuration, native timers and separate exact-configuration budget approval/enablement. Only zero-credit supported ATS and bounded Gmail scheduling can execute; paid-provider schedules are blocked.

## Runtime and preservation

Use `.\.venv\Scripts\python.exe scripts/resume_v2.py` from this repository to resume the existing application. It validates the original stores and shared budget; it refuses missing state or a second listener. Keep `DAPR_APP_ID=durable-agent`, project `default`, organization `puma-poggle-the-lesser`.

The original V1 and V2 stores remain under `.local/live-v2/milestone-a`; V2 private artifacts remain under its `v2-private` directory. The one global budget ledger is `.local/private/llm-budget.sqlite3`. The private master remains `.local/private/resume/master.tex`. Never reset these, rearm old checkpoints or replace them with a new ledger.

New discovery, mail, source and schedule stores live beside V2 state. Pre-V3 consistent SQLite backups are under `.local/private/backups/pre-v3-20261212T003931Z`. They are backups, not alternate active ledgers.

Private approvals and exact model packets are local under `.local/private/consent/v3`. They are not public artifacts. User-approved scopes do not authorize broader facts after future edits. A metadata-only Lever source refresh caused a safe consent pause; the user approved its exact refreshed packet. A narrow fix now recognizes equivalent official board/detail provenance without weakening material-change invalidation.

## Earlier checkpoint cost and boundaries (historical)

The existing $3 total authorization, $2.50 operational ceiling and $0.05/request cap remain. Current ledger: 34 lifetime attempts, $0.085955 accounted; V3 added 13 attempts and $0.037923. Outstanding reservations and unresolved requests are zero. These are accounted model estimates, not Firecrawl/service charges or measured cost savings.

No messages, applications, public post or sponsor feedback was sent. The scheduler is disabled. Existing ChatGPT automations were not changed. No V3 controlled crash was injected. Historical four-scenario V2 crash verification remains separate from normal V3 worker reload checks.

## Remaining review

The user must inspect personalized PDFs/materials, acknowledge exact policy/history uncertainty and manually apply or send any outreach. Unknown company restrictions stay unknown. Current watchlist coverage is incomplete, non-ATS pages remain unverified unless strict current employer metadata supports availability, and mailbox history is bounded/incomplete. Scheduler live recurring execution has not been verified.

Three distinct one-page personalized PDFs compiled and downloaded successfully; layout inspection passed. The final regression passed 470 tests. Worker 23932 preserved all 21 completed stage references across the normal reload with no new paid call. See PRODUCT_RESULTS.md and VERIFICATION.md.
