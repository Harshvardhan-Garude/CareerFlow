# CareerFlow portfolio

CareerFlow helps a candidate decide what to do next in a job search: which opportunity deserves attention, whether a referral should come first, which restrictions apply, and what needs review after preparation or a recruiter response. It combines durable workflow execution with local evidence and explicit human approval.

The [recorded hackathon version](https://github.com/Harshvardhan-Garude/CareerFlow/tree/careerflow-hackathon-v2-2026-12-11) is preserved at commit `021ecae`. V3 work on `codex/careerflow-v3` began after recording. [Product results](PRODUCT_RESULTS.md) separates the new measurements from the earlier demonstrations.

## Why this requires more than an application bot

A job search has decisions and long waits. Company limits can make one application slot scarce. Referrals may be helpful without being mandatory. A changed resume should invalidate an earlier approval. A worker may disappear while waiting for a response, and a message may arrive twice.

Those rules cannot depend on a model following a persuasive prompt. CareerFlow keeps known restrictions, history, approval versions and side-effect records in transactional local storage. Models can help interpret and prepare; they cannot waive a quota, invent a relationship or record an application merely because a link was opened.

## System design

```mermaid
flowchart LR
    UI[Local daily workspace] --> SQL[SQLite: jobs, history, approvals]
    UI --> WF[Versioned Diagrid workflows]
    WF --> ACT[Durable local activities]
    ACT --> PUBLIC[Employer ATS and public research]
    PUBLIC --> NASIKO[Nasiko public researcher]
    NASIKO --> FIRECRAWL[Authorized Firecrawl gateway]
    ACT --> GRAPH[Local Neo4j Relate evidence]
    GRAPH --> PREVIEW[Exact minimized packet preview]
    PREVIEW -->|Explicit approval| MODEL[Guarded direct OpenAI]
    MODEL --> MATERIALS[Local source-backed resume and drafts]
    MAIL[Read-only Gmail] --> REVIEW[Local matching and review]
    REVIEW --> SQL
    ACT --> SQL
```

Diagrid receives opaque run, event and artifact references plus safe status fields. Candidate records, full model results, documents and mailbox content remain in local stores. The public researcher receives public job/company queries, never private candidate or mailbox data. The persistent model ledger is independent of application data directories.

The original V1 assessment uses LangGraph. V2/V3 combine deterministic domain checks, structured model activities and actual Relate queries; they are not described as one monolithic LangGraph workflow. Private and synthetic views are visibly distinct.

## Engineering decisions

**Keep source of truth and graph context separate.** SQLite owns transactional application history and approvals. Relate is a rebuildable relationship projection. V3 uses candidate → evidence → skill ← job paths to select a bounded relevant fact set, with deterministic ranking reasons. A graph result is checked against verified local source facts before entering a consent packet.

**Authorize a packet before creating private work.** A read-only opportunity preview now precedes private workflow creation. Authorization binds the exact minimized data, profile version, job snapshot and destination. Changed inputs require a new review. Prior packet artifacts and profile/material versions remain available; earlier V2 runs keep their old packet and cache shape.

**Treat incomplete outcomes as incomplete.** The model ledger reserves conservative maximum cost before a paid request. Unknown outcomes keep the reservation and block automatic repetition. Hosted research requests persist their session identity and reconcile existing session history without replaying the tool call. Neither mechanism promises exactly-once billing inside another service.

**Use source-backed documents.** Private resume rendering selects exact verified claims and preserves the master. Reordering stays within the original employer/project entry to avoid moving a true accomplishment under the wrong employment record. Separate output versions protect previously reviewed files. Synthetic generation uses a known-safe static template because a private LaTeX preamble can contain contact macros or PDF metadata.

**Keep uncertainty visible.** Unknown company policy remains UNKNOWN. A narrowly scoped manual acknowledgment can address unknown policy or incomplete history while still enforcing every known restriction. An employee discovered on a public website is a researched contact proposal, not a claimed personal connection. Unverified search hits remain distinct from employer-confirmed postings.

**Make independent work independently recoverable.** V3 company and job checkpoints prevent one failed source from erasing another source's completed result. Mail processing separates observed records, ambiguous associations and durable event delivery. Normal private referral/follow-up durations are preserved separately from historical accelerated demonstrations.

## Observed results

| Scope | Measured result |
| --- | --- |
| Recorded V2 regression | 311 passing tests, no skips |
| Recorded V2 preparation | Real public Ramp job, synthetic candidate, seven completed stages, actual Relate/OpenAI and a compiled synthetic PDF; UNKNOWN policy retained |
| Recorded V2 durability | Research and paid-fit results reused after process changes; referral wait resumed under the same workflow; two copies of a synthetic response produced one history event and cancelled follow-up |
| Recorded hosted integration | Model-free Nasiko search/scrape consumed by CareerFlow; independent authenticated session/trace reads showed nine spans per verified trace |
| New V3 acquisition | Four public ATS sources: 1,388 raw records, 1,280 normalized; 72 broad candidates manually curated to eight employer-verified jobs |
| New native V3 batch | Eight imported jobs; 14 completed activities; completed batch remained available after reload |
| New main-app public research import | Two companies, two contact proposals and one general process claim; consumed hosted session retained; no invented quota, referral requirement or relationship |
| New private materials | Three explicitly approved preparations, seven completed stages each, three compiled and visually inspected private PDFs, six local unsent drafts; all strategies NEEDS_REVIEW |
| New normal reload check | Same three workflow IDs and 21 stage references; no additional model requests after reload; separate from controlled V2 crash proofs |
| New bounded V3 mailbox pass | Ten alert receipts produced 55 extractions; four responses remained ambiguous. Repeat pass reused ten receipts and 42 distinct existing opportunities, with zero new parses/imports or outbound writes |
| Final V3 regression | 470 passing tests in 118.27 seconds |
| Model ledger | $0.085955 lifetime across 34 attempts; V3 increment $0.037923/13 attempts; zero outstanding or unresolved reservations |

These results are deliberately narrower than “an autonomous agent found and applied to hundreds of jobs.” Only one of the existing thirty watchlist companies was checked in the first V3 acquisition. Some dates and company restrictions remain unknown. No actual application or outbound message was sent, and no hiring benefit has been measured.

## Recovery guarantees and limits

The recorded V2 research and AI scenarios preserve the same workflow IDs across changed process IDs. A committed paid-fit result was reused when its activity resumed; that scenario made one paid fit request. This is observed reuse, not a measured comparison against a separately executed naive baseline.

The V1 sandbox separately verified crash-after-acceptance reconciliation: a retried activity found the existing portal receipt, leaving one submission. Real applications in V2/V3 are manual, so the sandbox receipt guarantee must not be presented as an automated ATS submission guarantee.

Recovery still requires the same local data and artifact directories. Cloud workflow durability does not back up private local files. Unknown provider outcomes, changed evidence and missing official policy can block progress intentionally. The new V3 batch's normal reload persistence is not a new controlled crash test; daily scheduling remains disabled and has no live recurring-execution proof yet.

## Sponsor integrations in context

- **Diagrid:** actual durable activities, events and waiting in the recorded product; new native V3 discovery checkpoints.
- **Neo4j Relate:** actual local relationship queries supporting selected candidate evidence, with transactional truth kept in SQLite.
- **Nasiko:** a deployed, model-free public research agent using the authorized Firecrawl gateway, with consumed sessions and trace provenance. Private model calls use a separately guarded direct OpenAI route.
- **Firecrawl:** public discovery and company research; retrieved text remains untrusted evidence. Direct and hosted routes retain distinct provenance and accounting.

## Lessons and current limits

The most useful reliability boundary is the boundary around a decision or side effect: the exact packet approved, the artifact committed, the request session recorded, or the receipt reconciled. A retry is useful only when it knows what already happened.

Public-source quality is another boundary. A large feed count does not establish an open role, a useful match or a verified company rule. Reporting the funnel and its missing information makes the system more useful than maximizing the number of links shown.

The current desktop application is a local personal tool, not a production multi-user service. Broader watchlist coverage, resolution of unknown policy/history, human review of prepared materials and separately approved recurring execution remain follow-up work. The three private PDF compilations initially exposed malformed list wrappers; the renderer now repairs generated copies while keeping the master byte-identical, and all three outputs were recompiled without another model call. [Product results](PRODUCT_RESULTS.md) is the source for measured counts and dates; [sponsor feedback](SPONSOR_FEEDBACK.md) records concrete integration observations.

![V3 interface showing historical synthetic preparation records](assets/v3-synthetic-dashboard.jpg)

This current V3 interface screenshot uses the server-filtered synthetic demonstration view. Its four preparation records are historical synthetic V2 data, not the three new private results. The [public synthetic resume PDF](assets/v3-synthetic-resume.pdf) uses four existing synthetic facts and the new safe static template; the private master was never read during its generation. No private resume is published.

Historical visuals: [V1 tracker screenshot](screenshots/tracker.jpg) and [recorded V2 walkthrough](RECORDING_GUIDE.md). They illustrate the preserved submission.
