# CareerFlow handoff

Updated December 11, 2026. **The durable sandbox MVP and guarded provider layer are implemented. CareerFlow's own Gmail OAuth connection is now verified for profile access.** Its normal application workflow remains deterministic; the expanded nine-step provider workflow is still future work.

This is the current handoff for another chat. The latest action verified Gmail connectivity only: it did not rerun the full test suite, process mailbox content, generate a private resume, or make another paid model request.

## Repository and verified milestone

| Item | Current state |
| --- | --- |
| Repository | [Harshvardhan-Garude/CareerFlow](https://github.com/Harshvardhan-Garude/CareerFlow) |
| Origin | `https://github.com/Harshvardhan-Garude/CareerFlow.git` |
| Branch and GitHub default branch | `codex/careerflow-mvp` |
| Current code milestone | [`8ac2b9f`](https://github.com/Harshvardhan-Garude/CareerFlow/commit/8ac2b9f), budgeted model providers and private integrations |
| Earlier implementation/evidence milestones | `1293161` / `e5f3e1d` |
| Last complete local suite | **168 passed in 41.73 seconds, no skips** |
| Published validation | GitHub Actions passed for the code milestone |

CareerFlow has an independent Git root. No unrelated repository history or remote was reused. Documentation/evidence commits may follow the code milestone; use `git log -1` and `git status` to inspect the current checkout. Private environment files, credentials, resumes, databases and logs remain excluded from Git.

## Implemented product

Python/FastAPI serves a static dashboard for candidate facts, fixture/live-feed discovery, ranked opportunities, source-backed company policies, materials, approvals, application tracking and workflow timelines. It needs no frontend build. Synthetic candidate evidence and contacts make the public demo reproducible.

LangGraph performs deterministic evidence matching and strategy assessment. The domain layer implements APPLY_FIRST, REFERRAL_FIRST, HOLD, SKIP and NEEDS_REVIEW; rolling application limits, reapplication cooldowns, incomplete-history uncertainty, role ranking, transactional slot reservations and version-bound approval. Unknown policy is not treated as unlimited permission. Profile/job/draft changes invalidate approval. Generated resume claims must match verified candidate evidence; manual edits require renewed review.

Diagrid/Dapr runs real activities, durable referral/follow-up timers, external events and retries. The independent sandbox portal persists receipts before workflow completion. A stable idempotency key lets recovery reconcile an accepted submission without duplicating it. Recruiter responses are persisted before event delivery, preventing a timer race from restoring a cancelled follow-up. Reconsideration explicitly creates a new `-review-N` deliberation; crash recovery preserves the original workflow ID. Uncertain-submission reconciliation only looks up receipts and never resubmits.

SQLite is the transactional source of truth. Actual embedded Neo4j Relate provides candidate evidence, contacts, policies and application relationships through a rebuildable graph projection. An explicitly labeled LOCAL workflow simulator and optional JSON memory adapter support offline use.

Applications and recruiter/referral events remain **SANDBOX**. The app drafts outreach and handles one follow-up cycle; it has no real ATS, email/LinkedIn send, or production multi-user capability.

## Real Diagrid evidence

The verified identity is `durable-agent`, project `default`, organization `puma-poggle-the-lesser`. Reuse the existing identity and private connection settings.

| Scenario | Exact workflow instance | Observed result |
| --- | --- | --- |
| A: scarce application slot | `cf-ed322ca9f4f6450f90f83e9a385ad62f` | Two prior fixture applications; three competing starts; two roles held and one new sandbox submission |
| B: restart during referral waiting | `cf-a72c1f013c314d1c802c664b07abc999` | PID `10520` → `10972`; same workflow resumed; assessment executed once |
| C: crash after portal acceptance | `cf-0b3f3a0747124d358a5b0eb52b865018` | PID `10972` → `23124`; two submission activity executions, exactly one portal receipt, receipt reconciled |
| Native timer expiry | `cf-97dfed97b77842f7ac10f84946d2bf08` | 20-second referral wait → TIMED_OUT; after approval, 20-second follow-up wait → DUE; one receipt and no sends |

All displayed runs completed. Interrupted instances resumed without another start request. The Diagrid control plane independently confirmed named activities, timers and external events. Browser QA covered discovery, approval, receipt inspection, simulated interview response and follow-up cancellation.

Evidence: [A/B/C](evidence/careerflow-live.json), [cloud histories](evidence/careerflow-cloud-history.json), [timer expiry](evidence/careerflow-timers.json), [verification report](VERIFICATION.md). Earlier generic quickstart runs `crash-mxjfb7lcllew` and `crash-mxjfb7lcz6tn` are historical setup evidence, distinct from these CareerFlow runs.

## Providers, Gmail and cost

| Integration | Verified scope | What is not established |
| --- | --- | --- |
| Direct OpenAI | `gpt-5.4-mini` model metadata and one synthetic schema-validated generation; fresh-process cache reuse | No private resume sent; normal app workflow still defaults to offline model mode |
| Direct Firecrawl | Credential endpoint, one public `example.com` scrape and one one-result search | These direct calls do not verify Nasiko gateway access |
| Greenhouse | Public read-only job discovery with full descriptions | No ATS submission |
| Google policy source | Official three-per-rolling-30-day and same-job-90-day rules verified | Referral ordering and other companies' policies remain unknown without reviewed evidence |
| CareerFlow Gmail OAuth | User consent completed; exact `https://www.googleapis.com/auth/gmail.readonly` scope; valid token/client and live profile endpoint verified at `2026-12-11T21:56:21.716948Z` | Message read/search remain **NOT_TESTED**; no mailbox processing, send or draft methods |
| Connected Codex Gmail plugin | Separate read-only profile check succeeded | Its authorization is separate from CareerFlow's now-verified local OAuth token |
| Nasiko MCP/router/hosting/OTel | Guarded configuration paths and mocked provider tests | Gateway URL/token, router settings and OTel configuration are absent; no hosted deployment, gateway execution or hosted trace verified |

Use `careerflow.llm.LLMService` and `careerflow.retrieval.RetrievalClient`; the old telemetry router/gateway classes were retired. Model routes are explicit: offline, direct OpenAI or separately configured Nasiko. Retrieval can prefer a configured gateway and otherwise use a direct Firecrawl key, but never changes providers after an authorization or execution failure. Keys and endpoint destinations remain separate.

The single paid synthetic generation used **469 input and 107 output tokens**, conservatively accounted at **$0.000834**. Repeating the identical request in a fresh process used the persistent cache and added **$0**. At the recorded checkpoint, the ledger held one paid attempt, no outstanding reservations and **$2.499166** remaining under its **$2.50 operational limit**; the hard ceiling is **$3.00**, with a **$0.05 per-request cap**. Provider billing remains authoritative. Firecrawl credits are separate from model-token costs.

The shared ledger is `.local/private/llm-budget.sqlite3`. **Do not delete/reset it or substitute per-run ledgers for live calls.** It survives application data resets, reserves a conservative ceiling before network access, and blocks further paid calls after unknown outcomes or missing usage until billing evidence is reconciled. SDK retries and automatic model escalation are disabled. The default application model provider remains `offline`.

Safe results and source/pricing details are in [integration checks](evidence/integration-checks.json) and [INTEGRATION_STATUS.md](INTEGRATION_STATUS.md). The latest Gmail verification adds profile connectivity evidence; it does not change the recorded paid-attempt count or imply new full-suite execution.

## Private assets

| Ignored local location | Purpose |
| --- | --- |
| `.env` | Private settings and separate provider credentials |
| `.local/private/gmail/client_secret.json` | Local Google OAuth client configuration |
| `.local/private/gmail/token.json` | Authorized read-only Gmail token |
| `.local/private/resume/master.tex` | Private master LaTeX resume |
| `.local/private/llm-budget.sqlite3` | Global development budget and result cache |
| `.local/integration-checks/` | Metadata-only verification reports |

The OAuth client and TeX source were moved from their original download locations with hashes preserved; the original copies were removed. Private paths were updated in `.env`. The private directory and authorized token have restricted Windows ACLs for the current user and SYSTEM; token Git-ignore status was verified. Tokens, client contents, account addresses and candidate facts must not appear in public evidence or reports. No private candidate content was submitted in the provider smoke tests.

For the next chat, verification must remain metadata-only: do not send emails/applications or transmit private resume/mail contents to an external model. OAuth capability is not a standing request to inspect the mailbox. Actual message search/read processing needs a scoped user task before using that access.

## Run, test and inspect

From the repository root, use the existing environment rather than recreating credentials:

```powershell
.\scripts\Setup.ps1
.\scripts\Test.ps1
# Offline workflow simulator; model provider remains the configured default:
.\scripts\Start.ps1 -Local -Demo
# Real Diagrid, after stopping any previous worker under this identity:
.\scripts\Start.ps1 -Demo
```

The dashboard is at `http://127.0.0.1:8010`, API docs at `/docs`. Setup uses locked dependencies and the project `.venv`; Python 3.12.14 was verified. Local mode uses `.local/local-data`. `-Demo` accelerates waits; `-DataDir <path>` selects an existing run. Without `-Local`, the start script explicitly selects Diagrid and restores its process environment changes on exit.

The current dashboard health check confirmed PID `6852`, real Diagrid on port 8010, and Gmail `LIVE_VERIFIED` with the profile timestamp above. The selected model provider remains `offline`; the budget still records one paid attempt and no outstanding reservation. Check the current listener before starting another process. **Only one live worker may use `durable-agent` at a time**, even when HTTP ports differ. Stop only the previous worker you own; preserve identity and data directory for recovery. Do not use Uvicorn reload or multiple workers.

```powershell
# Local configuration metadata only; no external request:
.\.venv\Scripts\python.exe scripts/verify_integrations.py
.\.venv\Scripts\python.exe scripts/setup_gmail.py inspect
# Recheck the authorized Gmail profile; does not read/search messages:
.\.venv\Scripts\python.exe scripts/verify_integrations.py --provider gmail --live
# Equivalent dedicated profile probe:
.\.venv\Scripts\python.exe scripts/setup_gmail.py probe
# Fixed synthetic OpenAI smoke; identical request reuses the shared cache:
.\.venv\Scripts\python.exe scripts/verify_integrations.py --provider openai --live
# Public retrieval smoke; may consume Firecrawl credits:
.\.venv\Scripts\python.exe scripts/verify_integrations.py --provider firecrawl --live
```

Gmail consent has already completed; `scripts/setup_gmail.py authorize` is only needed if authorization must later be renewed. Do not repeat consent merely to inspect the existing token. The standalone gateway probe can only verify initialization/catalog access after configuration; real tool execution additionally requires a live authorized inbound Nasiko flow.

To reproduce the recovery scenarios, first stop the dashboard/other live worker under the same identity:

```powershell
.\.venv\Scripts\python.exe scripts/live_demo.py
.\.venv\Scripts\python.exe scripts/live_timers.py
```

Run the harnesses sequentially. Each owns its worker on port 8011 and creates ignored isolated data; it stops only its own processes. `--keep-running` leaves its last worker for inspection and therefore requires stopping that worker before another harness or dashboard starts. See [DEMO.md](DEMO.md).

## Next implementation boundary

The requested expanded flow has these exact future activity boundaries:

1. Search opportunities.
2. Retrieve individual job descriptions.
3. Research company policies.
4. Retrieve candidate evidence from Relate.
5. OpenAI fit analysis.
6. Generate strategy.
7. Tailor LaTeX resume.
8. Outreach generation.
9. Gmail response processing.

Provider calls, the model budget/cache and local Gmail authorization are prerequisites now available; the complete sequence is **not yet wired into the existing application workflow**. The current registered activities are `evaluate`, `prepare`, `waiting`, `referral_sent`, `referral_result`, `approval`, `submit`, `response` and `follow_up`. Keep their v1 history intact; introduce a new workflow version when adding the expanded sequence.

Remaining work includes evidence-preserving ingestion/tailoring of the private TeX resume, deliberate read-only Gmail search/message processing and normalized events, provider-backed durable activities with reusable results, and real Nasiko A2A hosting/routing/OTel verification if desired. A gateway call must preserve the current inbound authorized `traceparent`; do not fabricate one. Deterministic policy/approval guards must remain authoritative over model suggestions. Real ATS submission, outbound messages, repeated campaigns and production multi-user security remain outside the implemented scope.

## Source map

| Files | Responsibility |
| --- | --- |
| `careerflow/core.py`, `storage.py` | Domain invariants, SQLite and independent sandbox portal |
| `careerflow/workflows.py` | Real Dapr orchestration, external events and explicit local simulator |
| `careerflow/memory.py`, `providers.py` | Relate projection, Greenhouse and reviewed policy research |
| `careerflow/llm.py`, `llm_budget.py` | Structured model suggestions and persistent paid-request gate/cache |
| `careerflow/retrieval.py` | Explicit Nasiko/direct Firecrawl retrieval |
| `careerflow/gmail_readonly.py`, `integration_status.py` | Local OAuth/profile verification and safe capability status |
| `careerflow/api.py`, `static/` | Dashboard and API |
| `scripts/` | Setup, tests, recovery harnesses and integration probes |

Further context: [architecture](ARCHITECTURE.md), [integration status](INTEGRATION_STATUS.md), [sponsor details](SPONSORS.md), [verification](VERIFICATION.md), [source/license research](RESEARCH.md). Application code is original against documented SDKs; unlicensed starter implementation was not copied.
