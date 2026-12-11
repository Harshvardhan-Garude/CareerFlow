# CareerFlow implementation handoff

Updated December 11, 2026. **The end-to-end MVP is implemented, 168 automated tests pass, and its real Diagrid recovery demonstrations passed.** This replaces the preparation-only handoff. Historical starter verification remains available for attribution.

## Repository

CareerFlow has its own Git root and origin `https://github.com/Harshvardhan-Garude/CareerFlow.git`, on branch `codex/careerflow-mvp`, which is also the GitHub default branch. The sanitized implementation is published: implementation milestone `1293161`, live evidence/documentation milestone `e5f3e1d`. GitHub Actions passed on the published evidence milestone. Use `git log -1` for the latest documentation commit. No unrelated repository history or remote was reused. Keep private `.env`, `.local`, databases, logs, resumes and tokens excluded.

## Implemented product

Python/FastAPI serves a static dashboard with fixture/live-feed discovery, ranked opportunities, company policies, profile editing, evidence-grounded resumes, outreach drafts, approvals, tracker and workflow timelines. No frontend build is needed.

The domain layer implements five strategies, rolling application limits, cooldowns, incomplete-history uncertainty, scarcity-based ranking, transactional slot reservations, version-bound approvals and persistent application/interaction history. Unknown policy is fail-closed. New official-source research can update stored policy.

Real Diagrid/Dapr workflows use activities, durable referral/follow-up timers, external events and retries. LangGraph handles local evidence matching and policy assessment inside an activity. The application lifecycle still uses deterministic reasoning. A separate synthetic direct-OpenAI verification made one measured call; see the integration increment below.

Independent sandbox receipts survive worker failure. Recovery reconciles a stable key rather than duplicating a submission. Recruiter input is persisted immediately and cancels follow-ups even during a timer race. Users can regenerate changed materials, explicitly reconsider held/review opportunities after correcting facts, and perform lookup-only reconciliation for uncertain submissions.

Actual embedded Neo4j Relate supplies evidence/contact/policy/application relationships. SQLite remains the transactional authority. The optional local workflow simulator and JSON memory fallback are explicitly labeled.

## Verified evidence

| Scenario | Workflow | Result |
| --- | --- | --- |
| A | `cf-ed322ca9f4f6450f90f83e9a385ad62f` | Two prior fixture applications; three competing starts; one new sandbox submission |
| B | `cf-a72c1f013c314d1c802c664b07abc999` | Referral wait survived PID `10520` → `10972`; assessment executed once |
| C | `cf-0b3f3a0747124d358a5b0eb52b865018` | Crash after portal acceptance; PID `10972` → `23124`; two submit executions, one receipt |
| Timer expiry | `cf-97dfed97b77842f7ac10f84946d2bf08` | Native 20-second referral wait → TIMED_OUT; native 20-second follow-up wait → DUE; one receipt, no outbound messages |

Interrupted runs resumed without a new start request. The Diagrid control plane independently confirmed A/B/C completed, with named activity history, TimerCreated and external events. The browser flow was exercised through discovery, approval, receipt inspection, interview response and cancellation. Original MVP suite: **78 passed in 14.87 seconds, no skips**. The current integration increment passes 168 tests.

Public evidence: `evidence/careerflow-live.json`, `evidence/careerflow-timers.json`, `evidence/careerflow-cloud-history.json`. Read-only provider smoke evidence verifies five Greenhouse descriptions and Google's official 3/30-day and same-job 90-day policy. See `VERIFICATION.md` for boundaries and sources.

The generic quickstart `crash-mxjfb7lcllew` / `crash-mxjfb7lcz6tn` runs are historical setup proof, not the CareerFlow product demonstration.

## Running state and commands

The final dashboard is left running **LIVE Diagrid at `http://127.0.0.1:8010`**, with the existing verified A/B/C data. The private `.env` selects that data directory. The original quickstart worker was stopped. Do not start another worker under the same identity while this dashboard is running.

From the repository root:

```powershell
.\scripts\Setup.ps1
.\scripts\Test.ps1
.\scripts\Start.ps1 -Local -Demo
# Real Diagrid, after stopping the previous worker you own:
.\scripts\Start.ps1 -Demo
```

The local simulator uses `.local/local-data`. The start script explicitly selects Diagrid unless `-Local` is given and restores its environment changes on exit. Use `-DataDir` to inspect an existing isolated run.

The verified project is `default`, identity `durable-agent`. Reuse private connection values; never print or commit them. Preserve identity and data directory across recovery. Do not use Uvicorn reload or multiple workers.

To rerun A/B/C, **stop the live dashboard first**, then:

```powershell
.\.venv\Scripts\python.exe scripts/live_demo.py
```

The harness owns port 8011 and creates fresh ignored data. `--keep-running` preserves its last worker for inspection. Its logs/evidence contain measured PIDs, IDs, attempts, durations and receipts. It stops only processes it created.

## Configuration and limits

- Diagrid: actual CareerFlow lifecycle, restart recovery and native timers verified.
- Relate: actual local engine, no hosted Neo4j credentials needed.
- Greenhouse: one read-only public provider; qualification extraction is conservative and labeled heuristic.
- Policy research: one reviewed live source, Google. Other companies remain unknown without reviewed evidence; fixtures are synthetic/dated.
- Nasiko: router/MCP compatibility code exists, but normal app flow does not invoke it. Hosted deployment and traces are unverified.
- Real ATS, email/LinkedIn sending, mailbox sync, production authentication and multi-user deployment are not implemented.
- The workflow handles one follow-up cycle and drafts messages; it never sends them.
- Explicit reconsideration creates a new `-review-N` deliberation workflow. Crash recovery always retains the original workflow ID.
- Uncertain reconciliation only looks up a receipt. Missing/mismatched receipt keeps the case uncertain; it does not resubmit.

## Source map and next work

`core.py`/`storage.py`: domain and portal. `workflows.py`: Dapr orchestration. `memory.py`/`providers.py`: integrations. `api.py`/`static/`: dashboard. `scripts/live_demo.py`: recovery harness. Architecture, narration and sponsor details are in neighboring documents.

Application code is original against documented SDKs; unlicensed starter implementations were not vendored. Preserve attribution in `RESEARCH.md` and the historical test records. Next optional work is hosted Nasiko with real routed explanations/traces, broader policy sources, authorized production connectors and multi-user security. Preserve the reproducible sandbox and live durability evidence while extending it.

## Integration increment — December 11, 2026

The complete updated suite passed **168 tests in 41.73 seconds, no skips**. Direct OpenAI `gpt-5.4-mini` passed a synthetic structured-output test (469 input / 107 output tokens; conservative estimated cost **$0.000834**). Fresh-process cache reuse kept the paid-attempt count at one. The persistent ledger has no outstanding reservations, with a $2.50 operational limit and $3 hard ceiling. Do not erase `.local/private/llm-budget.sqlite3` or use per-run ledgers for live calls.

Direct Firecrawl credential/search/scrape checks passed. Nasiko MCP/router/hosted traces remain unavailable because their configuration and authorized inbound flow are absent. The connected Codex Gmail plugin works, but CareerFlow's separate OAuth token still needs user consent; no mailbox content was retrieved. The downloaded OAuth JSON and master TeX were moved into ignored `.local/private/gmail/client_secret.json` and `.local/private/resume/master.tex` with hash preservation and restricted Windows ACLs. Credentials were separated in the existing private `.env` without displaying them.

Use `scripts/verify_integrations.py` for local metadata, `--provider openai --live` for the cached synthetic smoke, and `scripts/setup_gmail.py authorize` for explicit read-only Google consent. See [INTEGRATION_STATUS.md](INTEGRATION_STATUS.md) for commands, source evidence, unavailable integrations and the exact nine future activity boundaries. Those future external operations are not yet wired into the existing application workflow. Keep existing v1 history intact when adding a new workflow version.
