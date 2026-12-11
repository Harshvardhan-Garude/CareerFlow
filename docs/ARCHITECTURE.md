# Architecture

CareerFlow separates recommendations, deterministic enforcement, durable orchestration and sandbox effects. The browser never receives provider credentials or controls the receipt database directly.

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

The current workflow handles one follow-up cycle and drafts messages. Later manual recruiter events can still update an applied application. It does not synchronize a mailbox or send messages.

## Modes and scope

- **LIVE:** Diagrid workflow execution; optional read-only Greenhouse and official-source research.
- **LOCAL:** LangGraph deterministic reasoning, SQLite, actual embedded Relate, measured local audit, or an explicitly selected JSON memory fallback.
- **FIXTURE:** Synthetic candidate, contacts and openings; dated/synthetic policies for repeatable scenarios.
- **SANDBOX:** Portal acceptance and simulated recruiter/referral events.

The LOCAL workflow backend persists phases/deadlines for offline testing. It is a development simulator, not a substitute claimed as Diagrid durability. Nasiko router/MCP adapters are optional code paths, currently unwired to normal assessment and not hosted-verified.

## Code map

| File | Responsibility |
| --- | --- |
| `careerflow/core.py` | Profile, matching, policy evaluation, strategy, materials, approvals, submission and tracking |
| `careerflow/storage.py` | SQLite transactions and independent sandbox portal |
| `careerflow/workflows.py` | Real Dapr orchestration, events, activity audit and explicit local runner |
| `careerflow/memory.py` | Relate graph projection and retrieval |
| `careerflow/providers.py` | Read-only Greenhouse discovery and cached official policy verification |
| `careerflow/telemetry.py` | Metadata-only local logs; paid providers live in llm.py and retrieval.py |
| `careerflow/api.py`, `careerflow/static/` | Dashboard, controls and normalized event API |
| `scripts/live_demo.py` | Reproducible A/B/C test with owned worker processes |

Historical generic quickstart evidence is retained separately. Current product evidence and scope limits are recorded in [VERIFICATION.md](VERIFICATION.md).
