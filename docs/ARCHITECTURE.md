# Architecture

CareerFlow connects public research, evidence-grounded reasoning, local resume generation and manual application/referral tracking. The latest post-submission increment adds native autonomous acquisition and durable referral management while preserving the V1 sandbox and recorded V2 submission. All versions register on one Dapr runtime under the existing `durable-agent` identity; the browser never receives provider credentials. Current measured outcomes are in [AUTONOMOUS_RESULTS.md](AUTONOMOUS_RESULTS.md); the V1/V2 sections below describe preserved architecture and historical verification.

## V2 workflow and privacy boundaries

The V3 [Career Map](CAREER_MAP.md) is a separate local read model, exposed through `GET /api/v3/career-map`. Native graph export queries Relate on its owner thread. Preparation and referral projections are joined by typed identities, with explicit saved resume-to-evidence links; legacy preparation contact edges are excluded so public contact proposals do not become personal relationships. The SVG viewer has no external dependencies or write operations.

Private node details are allowlisted. Redacted mode remaps identifiers and replaces identity/fact labels on the server, and its page never fetches the private dashboard. Synthetic mode separately reads only the synthetic profile and scoped preserved artifacts. All map responses use `no-store`; malformed modes and failures return fixed non-sensitive errors. The original workflow, consent and cost controls remain unchanged.

The loopback dashboard at `/v2` starts three separately registered workflows:

| Native workflow | Activity boundaries | Result |
| --- | --- | --- |
| `careerflow.discovery.v2` | `discovery_search` | One bounded source/company batch, with normalized opportunities stored locally |
| `careerflow.opportunity.v2` | `retrieve_jd`, `research_policy`, `retrieve_evidence`, `analyze_fit`, `strategy`, `tailor_resume`, `outreach` | Reviewed materials, followed by referral/approval/manual-application/follow-up waits |
| `careerflow.mailbox.v2` | `process_mail` | Read-only message classification, matching, deduplication and a durable local wake-up outbox |

Each company search gets its own discovery run; each selected opportunity gets its own research run. These are nine significant stage boundaries in total, plus narrowly scoped lifecycle event and transition activities. All provider I/O, graph reads, compilation and state changes occur inside activities. The native generators only interpret recorded results, wait for events and create timers from Dapr's recorded clock.

```mermaid
flowchart LR
  UI[Loopback dashboard] --> Local[Private local records and artifacts]
  Local -->|opaque run ID| Dapr[Diagrid V2 workflow]
  Dapr -->|stage and opaque IDs| Activity[Local activity worker]
  Activity --> Local
  Activity --> Public[Public ATS and Firecrawl reads]
  Activity --> Graph[Local Relate evidence]
  Activity -->|reviewed minimized evidence| Model[Guarded OpenAI provider]
  Activity -->|safe status and artifact reference| Dapr
```

Cloud activity results have an allowlisted envelope: `ok`, `run_id`, `status`, `result_ref`, and `error_code`. Workflow inputs, custom status and external event bodies contain identifiers and fixed metadata. Complete job descriptions, candidate evidence, model outputs, TeX, drafts and raw mail remain in local storage. Provider exception bodies are not serialized into cloud history.

Private resume ingestion is local and does not authorize transmission. A consent preview binds the exact minimized candidate packet and public job to their versions and a content hash. Each private model operation revalidates that authorization against captured input values. Raw resume source, contact details, source spans and mailbox contents are excluded. Synthetic evidence is explicitly labeled and needs no private-data consent.

Public retrieval strips recipient, authentication and tracking query parameters; only bounded job identifiers and language parameters survive. User-configured watchlist entries cannot supply their own verification labels. The optional hosted Nasiko researcher is built from seven explicitly allowlisted public source files, with no candidate database, resume, mail, model code or local credential file in its package. Its subprocess environment excludes unrelated provider secrets, and it has no direct-provider fallback. Hosted verification remains a separate integration claim.

## V2 persistence and paid-operation recovery

| Store | Authority and recovery |
| --- | --- |
| Private V2 `v2.sqlite3` | Jobs, candidate versions, material approvals, application history, normalized mail IDs and immutable artifacts indexed by stage/input hash |
| Private V2 `v2-workflows.sqlite3` | Run identity, external-event delivery outbox, activity attempts/PIDs, once-only demo checkpoint markers, and the explicit LOCAL command journal |
| `.local/private/llm-budget.sqlite3` | Repository-wide reservations, actual reported token usage and validated request-result cache; independent of application/demo data directories |
| Per-profile Relate files | Local graph projection queried for evidence, applications, policies and contacts; SQLite remains authoritative |
| Ignored resume and retrieval files | Original master, tailored outputs, compiler diagnostics and bounded public-research checkpoints |
| Diagrid workflow history | Completed safe activity results, external events and native timer state |

The LOCAL runner replays a persisted command journal and records deadlines for offline tests. It is labeled a simulator. Its results do not establish native Diagrid durability.

A completed activity is recovered from Diagrid history. If the process exits after an artifact or model result commits but before Dapr records completion, the activity can run again and reuse its local result. The model ledger caches by the exact provider request and validates cached output again. SDK paid retries are disabled. An unresolved provider outcome retains its reservation and blocks further paid calls; it is never treated as a successful zero-cost cache hit. There is no claim of exactly-once provider billing across an unknown network outcome.

The operational spending ceiling is $2.50, beneath the $3 hard ceiling, with a $0.05 maximum request reservation. Reported token usage is accounted conservatively; provider billing remains authoritative. Firecrawl credits are separate. Non-Google public policy research uses one search capped at two results and at most one official-domain page retrieval, with local checkpoints. Interrupted or failed retrieval outcomes require review instead of blind credit-consuming retries. Unsupported restrictions remain UNKNOWN.

Blocked stages wait for explicit human input. A corrected-input reassessment can repeat the sequence under the same workflow ID while reusing unchanged artifact references. V1's workflow body and registered names are preserved; V2 registration uses an optional callback before the shared runtime starts. Only one worker may use the identity at a time.

## V2 application and mailbox lifecycle

Material preparation can complete while strategy is HOLD or NEEDS_REVIEW. That makes evidence and drafts reviewable without asserting application eligibility. Deterministic policy, history and ranking checks remain authoritative. Fixture policies cannot authorize real opportunities; explicit fixture jobs bypass live source retrieval rather than requesting synthetic URLs.

A user may explicitly acknowledge displayed unknown policy or incomplete history for a manual decision. That acknowledgment binds the current facts and material snapshot; it does not mark the policy verified or override known quota, cooldown, duplicate or invalid-history checks. A later change invalidates the review. Human actions use distinct intent IDs, while retries of one intent and repeated mailbox message IDs remain deduplicated.

For REFERRAL_FIRST, the workflow waits for confirmation that the user sent the draft, then races a referral event against a native durable timer. A verified policy requiring referral before application constrains model strategy and is checked again before recording an application. Approval binds the current material version and snapshot; changes to policy, history or material inputs require reassessment. Opening an employer page has no application effect. An explicit manual confirmation revalidates the approved materials and eligibility before recording the application. CareerFlow performs no real ATS submission and sends no mail.

Mailbox reads are narrowly scoped and bounded. Raw messages are cached locally; local parsing produces normalized events with stable message IDs. Ambiguous matches go to a review queue. A relevant response commits cancellation before acknowledgement and before the wake-up event is sent. The local mailbox outbox transfers only opaque references to the workflow outbox, so a process exit between ingestion and delivery does not lose the wake-up. Follow-up generation rechecks cancellation when its timer fires. Mailbox application confirmations are observations and do not substitute for the user's explicit “Mark as applied” action.

## Recorded V2 verification scope

The safe evidence at `.local/live-v2/milestone-a/verification.json` records all four V2 recovery checks passing at **2:51:30 PM Pacific on December 11, 2026**, with `completed: true`. The earlier baseline completed its seven preparation stages at 2:33 PM under `cf-v2-c3a90c9b8d4d42eb9e6a629dc095f83d`; a corrected blocked run reused its JD, policy and Relate artifact references after PID `11904` changed to `17520`.

| Verified recovery | Workflow and recorded evidence |
| --- | --- |
| Committed public research | `cf-v2-6a41872333254d76b8f455bd078416d2`; crash/replay PID `18688` → `13084`, later completion PID `12708`; policy reference `v2-931f8e1b6b73499ca9857478b11f1657` reused twice across three activity attempts, with the prior JD reference preserved |
| Committed actual model output | `cf-v2-7e66e82cb7ce4222ad9d75a62129344f`; PID `12708` → `10992`; fit reference `v2-d9db294bfe3446cd966a62ceaafd6e60` reused on the second attempt, while completed JD retrieval had only one activity attempt |
| Native referral wait | `cf-v2-c3682dec52db431cb1689fec8064ba74`; PID `6872` → `1972` during the wait; the same workflow received its synthetic referral response and completed |
| Duplicate synthetic response | Two copies of one normalized message produced one history event on the referral workflow; state INTERVIEWING, referral RECEIVED and follow-up CANCELLED |

Research and AI recovery completed all preparation stages with strategy NEEDS_REVIEW; their native workflows remain RUNNING for human review, rather than claiming a real application completed. The synthetic referral lifecycle reached native COMPLETED. The report's overall `completed` flag describes the verification harness, not every opportunity workflow. These proofs used real Diagrid and guarded OpenAI calls with synthetic candidate evidence, public research and explicitly fixture referral/mail/application events. No mail was sent and no ATS application was submitted.

Final accounted development usage was **$0.048032 across 21 paid attempts**, including the earlier $0.000834 smoke. V2 added **$0.047198 across 20 attempts**, including two invalid outputs that remained fully accounted, with **zero unresolved reservations**. The AI checkpoint happened after its real result was committed; recovery reused that result and paid only for the remaining downstream operations. This does not prove exactly-once billing for an unknown network outcome. See [VERIFICATION.md](VERIFICATION.md) for independently inspected cloud metadata and later totals. Never infer a PDF, cryptographic signing, payload inspection or hosted integration from stage completion alone; inspect its separately recorded outcome.

## V1 sandbox workflow

The remaining sections describe the preserved V1 sandbox path and its existing evidence.

## Request and workflow path

1. FastAPI serves the static dashboard and typed local API. Mutations require a same-origin custom header. The server binds to loopback and has no production authentication.
2. `Service` persists candidate facts, jobs, evidence-backed policy records, application state, approvals, interactions and an append-only audit timeline in SQLite.
3. Starting an opportunity creates a persistent application and stable workflow instance. Repeated start calls reuse that application/run.
4. A Dapr workflow invokes activities for evaluation, materials, waits, approval, submission, response handling and follow-up. Activity attempts, durations and PIDs are recorded when execution actually occurs, not during orchestration replay.
5. The evaluation activity runs a LangGraph pipeline that matches verified evidence and evaluates deterministic company rules. Strategy selection then weighs fit, quota competition, known contacts and deadline urgency.
6. The workflow uses native Dapr external events and persisted timers. Database operations, clocks used for domain decisions, network reads and material generation run in activities. No long-running sleep implements a durable referral wait.
7. Submission commits a slot reservation, calls the independent sandbox portal, then records its receipt. Recovery first looks up the stable idempotency key.

## Sources of truth

| Store | Owns | Recovery behavior |
| --- | --- | --- |
| `careerflow.sqlite` | Candidate/job/policy records, applications, immutable submission history, reservations, interactions, audit | WAL transactions; `BEGIN IMMEDIATE` serializes competing quota changes |
| `sandbox-portal.sqlite` | Idempotency key, payload hash, accepted receipt and one-time crash marker | Commits independently before the workflow records completion |
| `workflow-events.sqlite3` | Application/run mapping and event delivery ledger; explicit LOCAL simulator phase/deadline | Events survive process restart; domain handlers tolerate redelivery |
| Diagrid workflow store | Real workflow history, completed activity results, timers and waiting events | Replays completed results and resumes pending work under the same instance |
| `memory.rl` | Rebuildable Relate projection | Candidate evidence, contacts, company policy and application relationships; never the quota authority |

The memory projection can be rebuilt from SQLite. Relate uses a dedicated owner thread because its connections are thread-affine. Projection failures are audited; they do not roll back an accepted sandbox submission or fabricate integration success.

## Policy and approval invariants

- A rolling window counts timestamps in **`(now - window, now]`**. An application exactly at the lower boundary no longer consumes a slot. A cooldown permits equality at its end. These are explicit implementation conventions; company sources may not specify timestamp precision.
- Rejections do not erase prior submission dates. Incomplete or future-dated history produces unknown eligibility. Company/requisition identifiers are normalized for comparison.
- Unknown company policy is not unlimited permission. Verified hard referral prerequisites are distinct from a referral-first strategy heuristic.
- Existing in-flight reservations count against quota. The current application does not count its own reservation twice. Different applications cannot consume the same last slot concurrently.
- Approval names the exact material version. Profile/job/draft changes invalidate it. Submission revalidates current policy, history, ranking, availability, approval and profile/job content before creating a new portal effect.
- Prepared resume claims must exactly match verified evidence IDs. Manual edits clear generated evidence mapping, are labeled user-provided, and need approval again.
- Submission payloads are frozen once submission begins. A known accepted receipt is reconciled as an existing fact; it is not resubmitted merely because later policy or profile data changed.

## Side-effect recovery

The sandbox idempotency key belongs to one persistent application. The portal refuses to accept different content under a key it has already seen. Its receipt includes the application, candidate and job IDs plus a payload hash.

The controlled test flag exits only the current worker after the portal commits and before CareerFlow records the receipt. The flag requires explicit demo/crash configuration, and the portal’s durable marker makes the crash happen once. On the next activity execution, receipt lookup succeeds and CareerFlow records APPLIED without another effect. A portal lookup or submission whose outcome cannot be confirmed becomes SUBMISSION_UNCERTAIN; reservations are retained where a submission was in flight.

This is retry-safe behavior for the implemented portal. It is not a universal exactly-once guarantee for arbitrary future ATS APIs. A real provider would need an equivalent stable request key, receipt lookup, or a manual reconciliation path.

The explicit reconciliation control only looks up a receipt and validates its key, payload hash and application/candidate/job identity. A missing or mismatched receipt stays uncertain. Separately, reconsideration after corrected facts starts a new `-review-N` deliberation for a completed held/review case. That deliberate new assessment is distinct from crash recovery, which preserves the existing workflow ID.

## Event ordering and follow-ups

Referral waiting starts after the user confirms the prepared request was sent. This confirmation records an interaction; the app itself sends nothing. A referral event or the timer resolves the wait. Human approval remains a separate event.

Recruiter responses are committed at input time before acknowledgement. This closes the race where a follow-up timer has already won and the workflow would discard a late event. Response ingestion is idempotent; follow-up generation checks cancellation, and a later waiting activity cannot demote INTERVIEWING or restore a cancelled follow-up.

The V1 workflow handles one follow-up cycle and drafts messages. Later manual recruiter events can still update an applied application. V1 does not synchronize a mailbox or send messages; V2's separate read-only mailbox workflow is described above.

## Modes and scope

- **LIVE:** Diagrid workflow execution; optional read-only Greenhouse and official-source research.
- **LOCAL:** LangGraph deterministic reasoning, SQLite, actual embedded Relate, measured local audit, or an explicitly selected JSON memory fallback.
- **FIXTURE:** Synthetic candidate, contacts and openings; dated/synthetic policies for repeatable scenarios.
- **SANDBOX:** Portal acceptance and simulated recruiter/referral events.

The V1 LOCAL workflow backend persists phases/deadlines for offline testing. It is a development simulator, not a substitute claimed as Diagrid durability. Nasiko deployment, authorized gateway execution and product consumption are separate claims; their current verified scope belongs in [INTEGRATION_STATUS.md](INTEGRATION_STATUS.md).

## Code map

| File | Responsibility |
| --- | --- |
| `careerflow/core.py` | Profile, matching, policy evaluation, strategy, materials, approvals, submission and tracking |
| `careerflow/storage.py` | SQLite transactions and independent sandbox portal |
| `careerflow/workflows.py` | Real Dapr orchestration, events, activity audit and explicit local runner |
| `careerflow/v2_workflows.py` | Separate reference-only V2 workflows, shared-runtime registration, event outboxes and LOCAL replay journal |
| `careerflow/v2.py`, `careerflow/v2_storage.py` | Private V2 artifacts, versioned consent, approval, manual history and normalized mailbox events |
| `careerflow/v2_discovery.py`, `careerflow/v2_mail.py` | Bounded public discovery/policy research and read-only mailbox parsing/matching |
| `careerflow/llm.py`, `careerflow/llm_budget.py` | Guarded structured model calls, conservative global reservations and validated result cache |
| `careerflow/resume.py` | Local evidence ingestion, exact-claim selection, template preservation and restricted compilation |
| `careerflow/v2_api.py`, `careerflow/static/v2.*` | V2 dashboard, private preview, review and manual tracking controls |
| `careerflow/memory.py` | Relate graph projection and retrieval |
| `careerflow/providers.py` | Read-only Greenhouse discovery and cached official policy verification |
| `careerflow/telemetry.py` | Metadata-only local logs; paid providers live in llm.py and retrieval.py |
| `careerflow/api.py`, `careerflow/static/` | Dashboard, controls and normalized event API |
| `scripts/live_demo.py` | Reproducible A/B/C test with owned worker processes |
| `scripts/live_v2_demo.py` | Resumable V2 baseline and four deliberate recovery scenarios; synthetic candidate and lifecycle events |

Historical generic quickstart evidence is retained separately. Current product evidence and scope limits are recorded in [VERIFICATION.md](VERIFICATION.md).


## V3 post-submission daily product

V3 adds `careerflow.discovery.v3`, `careerflow.mailbox.v3` and the opt-in `careerflow.daily.v3` coordinator. Existing V1/V2 workflow names and orchestration remain registered. Personalized preparation still follows the preserved V2 orchestration, with new inputs carrying job-specific evidence selection and real private wait durations (48-hour referral, seven-day follow-up). Historical workflow inputs retain their original timers.

```mermaid
flowchart LR
    UI[Daily dashboard /v3] --> Preview[Local exact-evidence review]
    Preview -->|Explicit packet approval| Prep[V2 preparation workflow]
    UI --> Discovery[V3 per-company discovery]
    ATS[Employer ATS APIs] --> Discovery
    FC[Direct Firecrawl] --> Sources[Bounded V3 source adapter]
    Sources --> Discovery
    Nasiko[Nasiko A2A researcher] --> Gateway[Firecrawl MCP gateway]
    Nasiko --> Research[Public policy and contact evidence]
    Research --> Memory[Neo4j Relate]
    Memory --> Preview
    Prep --> LLM[Direct OpenAI / persistent budget ledger]
    Prep --> PDF[Local source-backed LaTeX and PDF]
    Mail[Gmail readonly] --> Ingest[V3 incremental mail receipts]
    Ingest --> Review[Local matching and review queue]
    Review --> Prep
    Daily[Disabled daily coordinator] -. durable timer .-> Discovery
    Daily -. durable timer .-> Ingest
    Diagrid[Diagrid / durable-agent] --- Discovery
    Diagrid --- Prep
    Diagrid --- Ingest
    SQLite[Local SQLite: approvals, limits, artifacts, ledgers] --- Prep
```

Each V3 company and message is independently checkpointed. Unknown provider outcomes are not blindly retried; local records preserve receipts and completed artifacts. Diagrid history carries opaque references. The original local artifact stores must remain available after a worker restart.

Public contact proposals have sourced professional roles but do not create personal `KNOWS` relationships or invented email addresses. Relate supplies actual job-skill-evidence paths; transactional restrictions and approvals stay in SQLite. The public `/v3?mode=demo` projection is allowlisted on the server and reads preserved synthetic artifacts, never private mailbox enrichment.

The 10:00 America/Los_Angeles scheduler is disabled. Saving configuration revokes prior approval. Separate exact-configuration budget approval and enablement are required. Initially, only supported public ATS discovery and bounded read-only Gmail are executable; paid Firecrawl/Nasiko scheduling stays blocked until per-cycle accounting exists. No private model execution is scheduled.

## Autonomous discovery and referral increment — December 11, 2026 Pacific

The post-submission increment preserves existing orchestration names and local history while adding `careerflow.discovery.v4` and `careerflow.referral.v1` on the shared `durable-agent` runtime. The dashboard remains `/v3`; the new workflow version describes acquisition behavior, not a replacement of the preserved submission branch.

```mermaid
flowchart LR
    UI[Private daily dashboard] --> Acquire[Diagrid discovery v4]
    Employers[Thirty employer source adapters] --> Acquire
    Simplify[Simplify revision and listing cache] --> Acquire
    Saved[Saved public jobs and mail alerts] --> Acquire
    Acquire --> Rank[Local normalization and ranking]
    Rank --> Verify[Separate employer verification activities]
    Verify --> Shortlist[Verified shortlist and review flags]
    Shortlist --> Referral[Diagrid referral v1]
    Public[Nasiko hosted public research] --> Contacts[Public contact evidence]
    Imports[Local LinkedIn CSV and approved Gmail scope] --> Contacts
    Contacts --> Relate[Relate relationship projection]
    Relate --> Referral
    Hunter[Bounded direct Hunter provider] --> Referral
    Referral --> Draft[Local unsent draft and reviewed materials]
    Draft --> Human[User reviews and confirms manual sending]
    Human --> Wait[Durable referral deadline]
    Wait --> Recheck[Response or timeout reassessment]
    Recheck --> Action[Next action or closure]
```

### Acquisition and checkpoint boundaries

`autonomous_discovery.py` and `autonomous_workflows.py` implement plan, individual source acquisition, local rank, individual employer verification and finalization activities. Each source retains its own status and successful checkpoint. Employer adapters report successful, partial, blocked, failed and unsupported outcomes separately. Simplify persists source revision, normalized records and first-seen identity; source age and first discovery are distinct. Neither a repository listing nor a search result establishes an open employer application.

The original acquisition ran as `cf-v4-discovery-af4de94f63c64a9397273be04aa1cb6a` with 65 activities. It attempted all 30 employers: seven successful, nine partial, eight blocked, three failed and three unsupported. Simplify returned 18,048 records, including 3,072 active and 129 fresh active listings. Corrected ranking workflow `cf-v4-discovery-fdaec1d7f61249b0afd12bd7be6ed82f` completed with ten automatically shortlisted jobs. It reused saved acquisition artifacts and 26 usable employer proofs from thirty selected candidates, with zero new provider calls; four candidates without earlier proof remained unverified. Reusing a saved batch for a deliberate correction is distinct from recovering the same workflow instance.

Preparation and discovery now share reviewed Greenhouse routing metadata for configured employer domains. The adapter checks the official hostname and post identity before resolving an embedded `gh_jid`; an arbitrary URL cannot inherit a trusted employer mapping. This prevents a full careers-page scrape from silently replacing an already verified posting during preparation. The stored watchlist remains unchanged.

`V2Service.refresh_retrieval` is a narrow recovery action for a blocked opportunity before a completed fit assessment. An optional per-run retrieval revision changes only the JD retrieval cache key. The old artifact and attached stage reference remain until the replacement retrieval succeeds, with an audit event recording the revision. Completed or detached assessment artifacts, prior unknown outcomes and unfinished fit attempts prevent this repair. Consent and application approval are cleared; the method grants no new permission and does not resume the workflow. Runs without a revision retain their original cache keys and orchestration definitions.

### Relationship evidence and durable waits

`referrals.py` owns private contacts, interactions, lifecycle state, activity results, event deduplication and an event-delivery outbox. `referral_memory.py` projects the relationship evidence into actual Relate and queries employer relevance and confirmed relationship paths. Public professional proposals, LinkedIn connections, unconfirmed identity matches and established relationships remain distinct. Names alone never establish a personal connection. The measured consumption check retained three public proposals in a projection of 133 nodes and 151 relationships.

`referral_workflows.py` registers independently recoverable research, contacts, Hunter, strategy, materials and draft activities. Network requests and graph access occur in activities; orchestration receives bounded status envelopes and opaque local references. The initial draft creates no waiting timer. A reviewed draft and explicit confirmation of actual manual sending establish the referral deadline. Timers and external events cause reassessment, which checks current availability and deterministic restrictions. Response or closure cancels unnecessary follow-ups. Failed or unauthorized activities retain earlier results and block for review; event identity prevents duplicate application-level effects.

The event waiter is retained when a timer wins its race, preventing a later human update from being consumed by an abandoned waiter. Linked private preparations receive confirmed referral/application responses through the existing idempotent V2 event path; a decline is recorded explicitly rather than mislabeled received. Terminal referral events are processed as local no-ops and drained without signaling a completed cloud workflow. Referral and V2 outboxes are retried independently, so a delivery failure in one does not prevent the other from progressing. No physical backend-timer cancellation or exactly-once external billing is claimed; logical follow-up cancellation is checked before action.

Fresh native verification used `cf-referral-0cd9ae0714e748b5a01cfd8a30965c21` with an accelerated synthetic wait and real public research/committed Hunter context. PID 6820 → 13084 preserved the same ID, exact deadline and six completed stage references; Hunter attempts remained three. A simulated response led to NEEDS_REVIEW under unknown real company policy, leaving the native workflow RUNNING for human review. Separate synthetic workflow `cf-referral-d623769935e54afc8298e3400054609a` completed its timeout/application/response path: two duplicate response inputs produced one processed event, final INTERVIEWING and follow-up CANCELLED. These are new referral-workflow results, separate from historical V2 recovery. See [aggregate evidence](evidence/autonomous-verification.json), [independent cloud statuses](evidence/autonomous-cloud-metadata.json) and [lifecycle details](REFERRAL_LIFECYCLE.md).

`relationship_imports.py` imports only minimal fields from an optional official LinkedIn CSV and uses an exact persisted approval for bounded company-specific Gmail history. Raw mail and professional addresses remain local. `career_history.py` proposes associations using thread, requisition, URL, employer/title, verified contact and recorded date evidence. Proposals never create confirmed application history. Explicit confirmation validates real dates and job identity and deduplicates against profile and stored history before quota accounting. The four existing ambiguous receipts still produced zero supported proposals in the local read-only check.

### Separate provider accounting

Hunter's global private SQLite ledger reserves capacity before a targeted request, caches completed normalized name/domain results, records actual cost headers and blocks unknown outcomes. The initial allowance is three total attempts across restarts, now consumed by three verified lookups. Shared account credits decreased from 50 to 47; all results were accept-all and remain labeled uncertain for delivery. Completed result replay used zero network calls. Details and paths are in [HUNTER.md](HUNTER.md).

One bounded direct Firecrawl acquisition-fallback journal reported 29 reservations, 24 completed requests and five unresolved operations. This is a journal-specific checkpoint, not total Firecrawl usage for the increment or lifetime, and not measured retrieval credits. Separate direct contact research, later preparation retrieval and Nasiko gateway operations are excluded. Unresolved journal entries are retained without blind retries. Nasiko's hosted research journal is separate, and its zero model usage does not imply free retrieval.

Direct OpenAI uses the same global ledger: **43 attempts/$0.110305 accounted**, zero outstanding model reservations and zero unresolved model requests. This increment added **nine attempts/$0.024350** over the earlier 34-attempt/$0.085955 checkpoint. The $2.50 operational ceiling, $3 authorization and $0.05 request cap remain unchanged. These model totals do not settle the separate Firecrawl journal. No unattended paid schedule is enabled.

Both newly approved private preparations completed seven stages and compiled local PDFs: Snowflake `cf-v2-4e16d43b063e4b7db4e92b7df58c6577` and Pinterest `cf-v2-346e98fb2dd94cb9afe016e913d37d3d`. Their strategies remain NEEDS_REVIEW, not permission to apply. Pinterest's repaired official-source packet matched the originally approved transmitted facts; an internal hash change was reconciled without broadening the candidate/job scope. Earlier artifacts, consent history and the shared ledger were retained.

Verification includes the **605-test full regression**, followed by **32 focused ranking/workspace tests** and **47 focused routing, retrieval-repair, outbox and API tests**. The focused repairs were not represented as a new full-suite execution. Live acquisition, real Relate/Hunter/hosted research checks and the native referral evidence above are independently recorded in [VERIFICATION.md](VERIFICATION.md) and [INTEGRATION_STATUS.md](INTEGRATION_STATUS.md). No send or real ATS submission capability was added, and private review data remains excluded from the server's synthetic demo projection.
