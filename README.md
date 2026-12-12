# CareerFlow

> **V3 development after the hackathon:** work continues on `codex/careerflow-v3`. The recorded submission is preserved at [the stable V2 tag](https://github.com/Harshvardhan-Garude/CareerFlow/tree/careerflow-hackathon-v2-2026-12-11) (`021ecae`). New work and its limits are reported separately in [Product results](docs/PRODUCT_RESULTS.md) and [Portfolio](docs/PORTFOLIO.md); historical V1/V2 evidence below remains unchanged.
>
> Latest V3 verification: all 30 companies attempted, ten automatically shortlisted employer-verified jobs, persistent Simplify ingestion, three bounded Hunter lookups, and native referral restart/timeout/duplicate-event checks. Five approved private preparations now have compiled PDFs. Read [measured autonomous results and remaining limits](docs/AUTONOMOUS_RESULTS.md). The [synthetic dashboard screenshot](docs/assets/v3-synthetic-dashboard.jpg) and [synthetic PDF example](docs/assets/v3-synthetic-resume.pdf) contain no private results. Recurring scheduling remains disabled.

**Choose the right job, the right order, and the right moment—and keep the search moving after a worker crashes.**

CareerFlow is a durable job-search strategy agent built for Durable Agents Hack Day. It ranks opportunities against verified candidate evidence, checks company application rules and prior submissions, prepares grounded materials, waits for referrals and approval, and tracks the application through follow-up.

CareerFlow uses **real Diagrid/Dapr workflows**, a LangGraph assessment graph and **real embedded Neo4j Relate**. V2 connects public research, guarded OpenAI reasoning, local resume generation and read-only Gmail to durable activities. You review and submit real applications manually. The original sandbox demo and its recovery history remain available separately. A credential-free local simulator is visibly labeled.

The latest [V3 branch](https://github.com/Harshvardhan-Garude/CareerFlow/tree/codex/careerflow-v3) adds the daily action dashboard at `/v3`: automatic discovery, truthful source coverage, ranked relationship proposals, local unsent outreach and durable referral waits that begin only after manual send confirmation. Public Nasiko/Firecrawl research supplies sourced contacts; Hunter lookup results and private candidate facts stay local. The GitHub default and the local setup example below continue to target the recorded V2 submission.

**Career Map** adds a clickable view of resume evidence, skills, opportunities, prepared resumes and referral contacts. Open [the private map](http://127.0.0.1:8010/v3?view=map), [the redacted map](http://127.0.0.1:8010/v3?view=map&mode=redacted), or [the synthetic map](http://127.0.0.1:8010/v3?view=map&mode=demo). The redacted view anonymizes actual stored connections on the server; the synthetic view remains separate. Viewing the map starts no paid operation or workflow. See [Career Map usage and privacy](docs/CAREER_MAP.md).

## Live V2 workspace

Open [the V2 dashboard](http://127.0.0.1:8010/v2) after starting the app. It supports a recovered 30-company watchlist, Greenhouse/Ashby/Lever boards, bounded startup search, LinkedIn alerts through Gmail and manually supplied jobs. Employer confirmation is distinct from unverified alerts and search results.

Each opportunity has separate durable activities for full-description retrieval, company policy research, Relate evidence, OpenAI fit/strategy, LaTeX/PDF preparation and outreach. Cloud workflow records contain opaque local artifact references, not candidate evidence or email contents. Human approval, manual submission confirmation, referral waiting and follow-ups remain durable.

Private resume import stays local. Before using private evidence with OpenAI, review and authorize its exact minimized packet in the opportunity view. Public/synthetic verification needs no private-evidence authorization. No email sending, LinkedIn login automation or ATS submission is implemented.

The first real V2 opportunity completed all seven preparation activities with `gpt-5.4-mini`, actual Relate reads and a compiled PDF. Unknown company policy correctly requires review. See [V2 status and live evidence](docs/V2_STATUS.md), [integration status](docs/INTEGRATION_STATUS.md) and [the handoff](docs/HANDOFF.md) for exact verification and remaining limits.

To reopen this machine's existing verified workspace after its owned worker stops, run `.\.venv\Scripts\python.exe scripts/resume_v2.py`. The launcher requires the existing state and budget ledger, preserves the accelerated demo timers, and disables crash injection. It starts no demonstration or new workflow; pending work resumes through Diagrid. `--check` validates configuration and the free loopback port without starting a worker.

![Live dashboard with verified sandbox application history](docs/screenshots/tracker.jpg)

## Preserved V1 sandbox demonstration

- Synthetic candidate onboarding with editable structured facts, stable evidence IDs and a master resume.
- Reproducible fixture discovery and read-only live Greenhouse job-board discovery with full descriptions.
- Explainable required/preferred skill matches, evidence references, seniority gaps and ranked opportunities. Scores are heuristics, not hiring probabilities.
- Company-policy evidence with source, checked date, verification status and explicit unknowns. Google’s official policy can be verified on demand.
- APPLY_FIRST, REFERRAL_FIRST, HOLD, SKIP and NEEDS_REVIEW decisions. Competing roles are ranked before allocating scarce application slots.
- Transactional rolling-window limits, reapplication cooldowns, complete-history checks and concurrent slot reservations.
- Evidence-grounded Markdown resumes, known-contact outreach drafts and version-bound human approval. Editing the profile or draft invalidates approval.
- Real durable referral waits, approval events, activity retries, submission reconciliation and follow-up scheduling.
- Persistent tracker, normalized sandbox/manual recruiter responses, interview/rejection/offer updates and follow-up cancellation.
- Dashboard showing policies, drafts, next actions, activity attempts, worker PIDs, workflow IDs and sandbox receipts.
- Material regeneration, explicit reconsideration after corrected facts, and lookup-only uncertain-submission reconciliation.

## Run locally

Prerequisites: Python **3.11–3.13**. Verified on Windows with Python 3.12.14. The setup script installs the locked dependencies into a project-local `.venv`; no Node build is needed.

```powershell
git clone --branch codex/careerflow-v2 https://github.com/Harshvardhan-Garude/CareerFlow.git
cd CareerFlow
.\scripts\Setup.ps1
.\scripts\Start.ps1 -Local -Demo
```

Open [CareerFlow](http://127.0.0.1:8010). API reference: [interactive docs](http://127.0.0.1:8010/docs).

This command selects the persisted **LOCAL simulator** and real local Relate memory. The UI shows accelerated referral and follow-up timers. Click **Discover fixture jobs**, open an opportunity, and **Start workflow**. For Seedling AI, review the materials and approve the sandbox application. For Relay Labs, first confirm the referral request was sent, then simulate a referral or let the timer expire. No message is actually sent.

On other platforms with `uv` installed:

```bash
uv sync --locked
CAREERFLOW_WORKFLOW_MODE=local CAREERFLOW_DEMO=true \
CAREERFLOW_REFERRAL_SECONDS=20 CAREERFLOW_FOLLOWUP_SECONDS=60 \
uv run uvicorn careerflow.api:app --host 127.0.0.1 --port 8010
```

## Use real Diagrid durability

Copy `.env.example` to a private `.env` if one does not already exist. Supply the existing Diagrid identity’s connection values: `DAPR_API_TOKEN`, `DAPR_HTTP_ENDPOINT`, `DAPR_GRPC_ENDPOINT`, and `DAPR_APP_ID`. The verified setup used project `default` and identity `durable-agent`.

```powershell
$env:CAREERFLOW_WORKFLOW_MODE = 'diagrid'
.\scripts\Start.ps1 -Demo
```

Only one worker may run under this identity at a time. Stop a previous sample or CareerFlow worker that you own before switching. Keep the same identity and data directory across a recovery restart. Do not use Uvicorn `--reload` or multiple workers for the demo.

Normal defaults are a 48-hour referral wait and a seven-day follow-up wait. `-Demo` uses 20 seconds and 60 seconds unless explicitly configured. Missing selected Diagrid credentials cause an error; they never silently select the simulator.

## Verified recovery demonstration

The CareerFlow-specific live run completed on December 11, 2026:

| Scenario | Observed result |
| --- | --- |
| A — Two of three company slots already used | Three workflows started concurrently; the strongest role used one remaining slot, the other roles were held, and repeat actions produced one new receipt |
| B — Restart during referral waiting | Worker PID changed from `10520` to `10972`; the same workflow resumed and assessment executed once |
| C — Crash after portal acceptance | Worker killed itself after acceptance; replacement PID `23124` retried submission, recovered the existing receipt and left exactly **one** sandbox submission |

The native workflow histories, IDs, activity attempts and receipts are summarized in [verification](docs/VERIFICATION.md). These are CareerFlow runs, separate from the earlier generic quickstart proof.

To reproduce, stop any other worker using the same Diagrid identity, then run:

```powershell
.\.venv\Scripts\python.exe scripts/live_demo.py
```

The script creates isolated synthetic data, owns its worker processes on port 8011, restarts them for the two failure scenarios, and writes evidence under ignored `.local/live-demo/`. It stops its own worker on completion. It does not stop unrelated applications. Use `--keep-running` only if you want its final worker left running. See the [three-minute demo script](docs/DEMO.md).

## Tests

```powershell
.\scripts\Test.ps1
# Or:
.\.venv\Scripts\python.exe -m pytest -q
```

**311 tests passed with no skips in the V2 regression run.** Tests cover policy boundaries, cooldowns, unknowns, job deduplication, concurrent reservations, evidence validation, approval invalidation, duplicate submission, receipt reconciliation, referral timing, persistent state and recruiter-response cancellation. Native Relate tests use the actual embedded engine. Mocked provider tests and the LOCAL workflow simulator are distinguished from the separately executed real Diagrid runs, including native timer expiry. Exact results are in [docs/VERIFICATION.md](docs/VERIFICATION.md).

## Architecture and sponsor roles

```mermaid
flowchart LR
    UI[Dashboard / FastAPI] --> D[Domain guards and SQLite]
    UI --> WF[Versioned Diagrid workflows]
    WF --> A[Durable activities]
    A --> D
    A --> G[Neo4j Relate evidence and history]
    A --> R[Employer APIs / direct Firecrawl]
    A --> N[Nasiko public research agent]
    A --> L[Guarded direct OpenAI]
    A --> M[Local resume rendering / read-only Gmail]
    WF --> T[Durable timers and human events]
    A --> V1[Preserved V1 LangGraph / sandbox portal]
```

SQLite is the source of truth for transactional application state, approval versions and quota reservations. The separate portal database records the side effect before workflow completion, which lets recovery reconcile rather than duplicate it. Relate supplies graph-based evidence/contact/policy retrieval. More in [architecture](docs/ARCHITECTURE.md) and [sponsor integration details](docs/SPONSORS.md).

OpenAI, Nasiko-router and offline provider configurations remain separate. Model calls use validated JSON, a persistent $2.50 operational/$3 hard ceiling and result caching. V2 uses direct OpenAI for reasoning and direct Firecrawl for independent discovery. CareerFlow's own `gmail.readonly` authorization supports bounded local alert/response ingestion. Hosted Nasiko research has its own sanitized model-free package and independent verification; direct OpenAI never counts as Nasiko integration. See the [integration status report](docs/INTEGRATION_STATUS.md).

## Data, attribution and limits

Only synthetic candidate facts, contacts and job fixtures are public. `.env`, `.local`, private resumes, credentials, databases and logs are excluded from Git. This is a loopback, single-candidate hackathon app, not a production multi-user deployment. A future real ATS or outbound messaging integration would require explicit approval and authorized APIs; none is implemented here.

Resume tailoring selects exact verified evidence; it does not generate new accomplishments. Review edits invalidate approval. V2 preserves the private master template and compiles derived files with Tectonic's untrusted mode when available. Google has a reviewed policy source; bounded research for other companies remains UNKNOWN unless its evidence establishes a rule. Model suggestions cannot create verified restrictions. A live opening is not proof of a verified company policy.

The preferred [Nasiko/LangGraph starter](https://github.com/nasiko-ankit/brief-graph-diagrid) and [official Diagrid quickstart](https://github.com/diagridio/catalyst-quickstarts) were inspected and run unchanged before product work. CareerFlow’s application code is newly implemented against the documented SDKs; no unlicensed starter implementation was copied. Dependency licensing, source revisions and attribution are recorded in [RESEARCH.md](docs/RESEARCH.md). The Diagrid package has its own BUSL-based terms; Relate is Apache-2.0.

See [the current handoff](docs/HANDOFF.md) for implemented scope and remaining work.

## Verify optional providers safely

```powershell
# Local metadata only; no remote calls:
.\.venv\Scripts\python.exe scripts/verify_integrations.py
# Tiny synthetic direct OpenAI test, budgeted and cached:
.\.venv\Scripts\python.exe scripts/verify_integrations.py --provider openai --live
# Separate routes; missing credentials are reported explicitly:
.\.venv\Scripts\python.exe scripts/verify_integrations.py --provider firecrawl --live
.\.venv\Scripts\python.exe scripts/verify_integrations.py --provider gateway --live
# First-time Gmail setup only; skip authorization when the private token already works:
.\.venv\Scripts\python.exe scripts/setup_gmail.py authorize
.\.venv\Scripts\python.exe scripts/verify_integrations.py --provider gmail --live
```

Keep `CAREERFLOW_LLM_PROVIDER=offline` for the existing synthetic application demo. Direct model settings and Nasiko router settings are separate in `.env.example`. The budget ledger and validated result cache live in `.local/private/llm-budget.sqlite3`; do not delete or relocate this ledger to reset spending. One attempt is allowed per exact input, with SDK retries disabled. Unknown outcomes block further paid calls until verified billing reconciliation. The development limit covers calls through this application; unrelated use of the same OpenAI account is outside its ledger.

The Gmail helper requests only `gmail.readonly`; it has no send or draft-write method. Store the OAuth JSON, token and private TeX source only under ignored private paths. No private resume or Gmail content is used by the synthetic verification.
