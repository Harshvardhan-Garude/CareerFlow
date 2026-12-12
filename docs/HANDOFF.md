# CareerFlow handoff

**Current continuation: V3 post-submission development.** Read [V3 status](V3_STATUS.md), [product results](PRODUCT_RESULTS.md), [submission preservation](SUBMISSION.md) and [portfolio](PORTFOLIO.md) first. The working branch is `codex/careerflow-v3`; GitHub default and recorded release stay V2. The following V2 handoff is retained as historical context, not the current implementation/test count.

Local daily workspace: `http://127.0.0.1:8010/v3`; synthetic-only demo: `http://127.0.0.1:8010/v3?mode=demo`. Existing runtime state and shared budget must be preserved. No schedule or outbound application/email is enabled.

## Career Map continuation

The daily dashboard now includes a read-only Career Map. Private URL: `/v3?view=map`; actual redacted structure: `/v3?view=map&mode=redacted`; separate synthetic records: `/v3?view=map&mode=demo`. See [CAREER_MAP.md](CAREER_MAP.md) for navigation and privacy boundaries. The map joins stored resume evidence, skills, employer opportunities, preparation/resume versions and evidence-backed referral contacts. It starts no provider request or workflow, and private graph viewing does not grant model-transmission or sending approval.

`career_map.py` serves allowlisted graph read models, `GraphMemory.export_graph` queries actual Relate on its owner thread, and `static/career-map.js` provides the interactive viewer. The redacted page must never load the private dashboard or private map response. The original synthetic demo remains private-read-free. Legacy preparation contact edges are excluded from the combined view so publicly discovered professionals are not mislabeled as known relationships. SQLite and workflow stores remain authoritative.

The verified map contains 211 nodes/330 relationships, including fourteen resume-evidence items, five preparation/resume pairs, two referral records and four contacts. Its 120 stored jobs include records beyond the current ten-job shortlist. The redacted response retains the same topology without private labels, details or actions; the separate synthetic view has 33 nodes/84 relationships. All five compiled PDF links are available locally. See the latest verification section for checks and runtime preservation.

Current worker after the final map reload: PID 10096, launcher 21172, still `durable-agent` on port 8010 in Diagrid mode. All fifteen V2 run records, four referral records, the master hash and shared ledger match the pre-map baseline. The focused integration suite passed 73 tests, the final label/privacy subset passed 11, and the complete tree collects 654 tests. Published CI checks the complete suite plus the persistent synthetic UI/navigation/privacy smoke. No paid/provider operation was started; model accounting remains 43 attempts/$0.110305.

## Latest autonomous discovery and referral increment

Read [AUTONOMOUS_RESULTS.md](AUTONOMOUS_RESULTS.md), [HUNTER.md](HUNTER.md), [REFERRAL_LIFECYCLE.md](REFERRAL_LIFECYCLE.md) and [VERIFICATION.md](VERIFICATION.md) for the new measured results. This supersedes the earlier manually curated eight-job checkpoint, while retaining its artifacts and all V1/V2 histories.

- Actual native acquisition attempted all 30 watchlist companies: seven successful bounded checks, nine partial, eight blocked, three failed and three unsupported. These statuses do not establish complete company-wide inventories. Simplify returned 18,048 records, including 129 fresh active listings. The acquired funnel contained 1,433 candidates, 1,096 unique after 337 duplicates, and 30 employer-verified descriptions.
- Corrected automatic ranking produces ten U.S. opportunities from preserved acquisition and verification artifacts, with no new provider calls. Canadian location ambiguity and unsupported hardware/robotics matches were fixed; one graduate role remains explicitly conditional. The corrected workflow is `cf-v4-discovery-fdaec1d7f61249b0afd12bd7be6ed82f`; original acquisition is `cf-v4-discovery-af4de94f63c64a9397273be04aa1cb6a`.
- Native referral recovery `cf-referral-0cd9ae0714e748b5a01cfd8a30965c21` preserved its ID, deadline and six stage references across worker PIDs 6820 → 13084. Its committed Hunter result was reused; three lookup attempts remained three. The simulated received referral correctly ended at NEEDS_REVIEW for unknown real policy.
- Separate synthetic lifecycle `cf-referral-d623769935e54afc8298e3400054609a` expired its native timer, reached manual application readiness, and processed two identical response inputs once. Final INTERVIEWING, follow-up CANCELLED. No real communication or application was performed.
- Three public professional proposals are held in actual Relate memory. Two private Ramp lifecycles contain unsent email and LinkedIn drafts; neither has a send confirmation or waiting deadline. Hunter is globally capped at three initial attempts, all consumed: three ACCEPT_ALL results, one found/two inferred, three credits, balance 50 → 47. No extra verification calls.
- Approved Ramp/Palantir Gmail history scope was 90 days, five messages each, both returned zero. The four prior ambiguous application receipts still have no sufficiently supported associations. History remains incomplete. Repeated job-alert synchronization reused ten receipts and imported zero new opportunities.

Preserved runtime: worker PID 22676, launcher 11120 after the publication reload (previous worker 11944); confirm `/api/health` rather than trusting a historical PID. Same `durable-agent`, project `default`, organization `puma-poggle-the-lesser`, port 8010. Reopen only with `scripts/resume_v2.py` after the owned process stops. Do not run multiple workers, reset the stores, rearm completed demonstrations, or copy a backup into the active budget path.

New stores and evidence:

| Ignored location | Purpose |
| --- | --- |
| `.local/live-v2/milestone-a/v2-private/autonomous-discovery/` | Versioned acquisition/ranking artifacts and checkpoints |
| `.local/live-v2/milestone-a/v2-private/autonomous-sources/employers/` | Public response cache and truthful per-company coverage |
| `.local/autonomous/simplify/` | Local-only upstream dataset, revision and ingestion cursor; do not redistribute |
| `.local/live-v2/milestone-a/v2-private/referrals/` | Transactional referral records, private contacts/results and Relate projections |
| `.local/private/hunter/hunter.sqlite3` | Sole active Hunter reservations, results and consumed three-attempt cap |
| `.local/private/relationships/` | Exact professional-history scopes and optional local CSV imports |
| `.local/private/consent/autonomous/` | Exact user approvals and restored Pinterest packet equivalence proof |
| `.local/autonomous/backup-before/` | Consistent pre-increment backups; never use as active ledgers |
| `.local/autonomous/materials-verification.json` | Private generated-document paths and layout checks |

The two new preparation IDs are Snowflake `4e16d43b063e4b7db4e92b7df58c6577` and Pinterest `346e98fb2dd94cb9afe016e913d37d3d`. Pinterest revealed a source-routing mismatch: its official Greenhouse discovery URL had fallen through to a broad careers-page scrape during preparation. The adapter now uses the reviewed employer mapping with host/job identity guards. An audited retrieval revision retains the original artifact and refreshes only the blocked pre-model retrieval. Original workflows without that revision keep their original cache keys. The restored transmitted facts match the user's first approved packet exactly; only its internal job hash changed.

Validation: the complete 626-test regression passed in 300.20 seconds after routing, retrieval-repair and outbox changes. Subsequent focused checks cover final review repairs; published CI checks the final complete tree. The repaired terminal outbox drains late events locally without repeatedly signaling a completed cloud workflow. Private and synthetic views were checked separately. Current financial totals and document results are in the final verification section below and [sanitized evidence](evidence/autonomous-verification.json).

Open `/v3` → Today for the automatic shortlist, Referrals for unsent outreach, Needs attention for preparation/history review, and Discovery for coverage. Private packet approval never means permission to send or apply. Morning Simplify and the 30-company sweep are manually triggerable; the existing disabled scheduler cannot yet coordinate separate 8 AM/10 AM source cycles. A new version and exact schedule/budget review are still required. No Career Scout automation was changed.

### Final materials and accounting

Both new approved preparations finished all seven stages: Snowflake Backend fit 84 with seven source-backed claims, and Pinterest Data Analytics Engineer II fit 78 with eight. Each compiled to a distinct one-page PDF preserving the master design. All 15 selected claims were found in the PDFs; visual checks found no clipping or significant overlap. Each compile recorded four minor 0.56-point TeX box warnings. Exact private paths and verification are in `.local/autonomous/materials-verification.json`; never publish that file or the PDFs. Five private prepared opportunities now exist in total. Both new strategies remain NEEDS_REVIEW for policy/history uncertainty, not failed preparation.

The shared OpenAI ledger contains 43 lifetime attempts and $0.110305 accounted, with zero outstanding reservations or unresolved requests. This increment added nine attempts and $0.024350. The existing $3 authorization, $2.50 operational ceiling and $0.05 request cap remain. The direct Firecrawl discovery journal records 29 reservations, 24 completed and five unresolved; this excludes other public contact/policy/preparation retrieval and is not a credit invoice. Unknown billable outcomes are not automatically repeated. Hunter independently consumed three credits, leaving 47 in its observed shared pool.

Preservation checks retained all 13 original V2 run IDs and their completed stage references, and confirmed the private master unchanged. The running worker's final health check returned PID 22676 and `workflow_mode=diagrid`. The two real Ramp referral records retained their IDs, states, deadlines and stage references across the final reload and remain AWAITING_OUTREACH_REVIEW, without a sent timestamp or deadline. The ledger stayed at 43 attempts/$0.110305. The latest sanitized measurements are [autonomous verification](evidence/autonomous-verification.json) and independently read [Diagrid metadata](evidence/autonomous-cloud-metadata.json). No real message or application was sent.

Final review fixes passed 63 focused source/API tests and 43 referral/outbox/API tests. The complete suite now collects 643 tests; published CI verifies the final tree. Incomplete LinkedIn rows remain local with explicit skipped-projection counts, future posting dates require review without a freshness bonus, source bounds match the 200-record adapter limit, and known-company ATS identities fail closed without reviewed mappings. A later confirmed offer/rejection/closure after INTERVIEWING updates local tracking without restarting completed orchestration.

## Historical V2 handoff

Updated December 11, 2026. **V2 is implemented and published, its first live opportunity completed preparation, all four real V2 recovery scenarios passed, and the complete regression run passed 311 tests.** Additional native startup/manual discovery checks and the published core's CI also passed. Hosted Nasiko search, scrape and native product consumption passed; observability evidence is detailed below.

This is the continuation guide for another chat. Preserve existing workflows, local databases, private assets, the shared budget and V1 evidence. Do not recreate infrastructure or start the project over.

## Repository and work in progress

| Item | State |
| --- | --- |
| Repository | [Harshvardhan-Garude/CareerFlow](https://github.com/Harshvardhan-Garude/CareerFlow) |
| Origin | `https://github.com/Harshvardhan-Garude/CareerFlow.git` |
| Current working branch | `codex/careerflow-v2` |
| Earlier published milestone | [`8ac2b9f`](https://github.com/Harshvardhan-Garude/CareerFlow/commit/8ac2b9f), guarded providers/private integrations on the earlier MVP branch |
| Earlier implementation/evidence milestones | `1293161` and `e5f3e1d` |
| Published V2 milestone | [`99aea55`](https://github.com/Harshvardhan-Garude/CareerFlow/commit/99aea55), pushed to `origin/codex/careerflow-v2` |
| Complete V2 regression | **311 passed in 102.69 seconds, no skips**; later focused policy/outreach/mail guard checks also passed |
| V2 CI | [GitHub Actions run 48893332824](https://github.com/Harshvardhan-Garude/CareerFlow/actions/runs/48893332824) succeeded for full commit `99aea55d86475fd79c81e79ab29cd92e9e95030e` |

Use `git branch --show-current`, `git status --short` and `git log -1` before editing. CareerFlow has an independent Git root; unrelated project history/remotes were not reused. The earlier 168-test provider milestone and passing GitHub Actions result remain historical evidence, not the current V2 count.

## Product and workflow structure

The original dashboard remains at `/`; V2 is at `/v2`, with routes under `/api/v2`. Both share one FastAPI process and the existing Dapr worker. There is no frontend build step.

V2 has separate `careerflow.discovery.v2`, `careerflow.opportunity.v2` and `careerflow.mailbox.v2` workflows. Opportunity activities are `retrieve_jd`, `research_policy`, `retrieve_evidence`, `analyze_fit`, `strategy`, `tailor_resume` and `outreach`. Discovery uses `discovery_search`; mailbox processing uses `process_mail`. Activities persist input hashes and opaque result references. Corrected inputs can reassess within the same V2 workflow; unchanged results are reused. A paid failure blocks until explicit correction, and the global guard prevents repeating unresolved requests.

Cloud inputs/results/events contain opaque run/artifact/event IDs, statuses and fixed error codes. Full descriptions, candidate evidence, provider results, documents and mail stay local. Cloud durability does not back up local artifacts: recovery requires the same identity, workflow ID and V2 directory.

Implemented discovery includes:

- A recovered 30-company watchlist. The original 25 were supplemented by Stripe, Databricks, Snowflake, Workday and Qualcomm from the existing tracker. Historical tracker timestamps are not new verification.
- Public Greenhouse, Ashby and Lever adapters; full descriptions, canonical URLs, company/requisition deduplication, provenance and verification labels.
- Bounded startup research, pasted URLs/full descriptions, and LinkedIn alerts parsed locally from scoped Gmail reads.
- An optional hosted Nasiko public-research source, with bounded queries/results, verified gateway search/scrape and consumed session/trace provenance.

Alerts and search hits remain UNVERIFIED until employer-source confirmation. Full descriptions are retained. Oversized model requests block rather than silently dropping unseen content. An obvious unsuitable senior leadership title can be skipped without a model call. A missing startup-history file was not fabricated.

Additional native checks completed: startup workflow `cf-v2-ce353bf494ae48628c5d93eb8305f9d6` returned three UNVERIFIED public results through direct Firecrawl; manual-URL workflow `cf-v2-651e6b63ea6b43898bf347b1861e9a56` returned one OPEN_VERIFIED employer result and reused the same Ramp job identity, retaining Ashby/manual-URL provenance. Safe metadata is `.local/integration-checks/v2-additional-discovery.json`. These checks added no model spending.

V1 uses a LangGraph assessment graph. V2 reuses deterministic matching/policy helpers and guarded structured model stages. SQLite remains authoritative. Separate actual embedded Relate files provide evidence, contacts, policies, application relationships and material/interaction projections; the graph is rebuildable and does not replace transactional checks.

## Private evidence and materials

The private master is `.local/private/resume/master.tex`. It was ingested locally into fourteen source evidence records; the original bytes remain unchanged. **The private profile has not been authorized for external model transmission.** All live model/recovery verification uses synthetic evidence.

Import is not transmission consent. Each private opportunity has an exact minimized packet preview. Authorization binds the packet hash, profile version, public job version and official OpenAI destination. Names, contact details, raw TeX, source spans/paths and mail are excluded. Private evidence cannot use the Nasiko model route; public research never receives candidate evidence.

The current packet includes all verified evidence facts with an allowlist of fields and redaction; it does not yet select a job-specific evidence subset. A local size-only check of the fourteen-fact profile and an existing public JD produced a conservative request bound of 14,260/16,000, without a model call or transmission. Longer descriptions/context may intentionally block. A relevant-fact subset is a future improvement; do not weaken the budget/privacy guard to force a large request through.

Tailoring selects exact verified claims and source spans; it does not invent achievements or freely rewrite accomplishments. The derived document preserves the master design. Tectonic compilation uses fixed untrusted/no-shell-escape behavior and a restricted child environment. Failure keeps the source and a private diagnostic log. A one-page synthetic PDF from the live opportunity was inspected; this is not proof of a private tailored PDF.

Edits invalidate approval. Local screening answers use verified claims and stated preferences. Citizenship, work authorization, sponsorship and salary are not inferred: they remain `NEEDS_USER_INPUT` unless explicitly confirmed facts exist.

Outreach is unsent. The model selects evidence/intents; local rendering adds a verified recipient or leaves it unnamed. If a model plan is empty but a verified contact exists, one referral draft can be composed locally from exact evidence and is labeled `LOCAL_VERIFIED_EVIDENCE_FALLBACK`. This creates no new paid call or private transmission. The first live Ramp result had no addressed drafts because no verified contact was supplied.

## Manual applications, policies and uncertainty

Real submission is manual: review materials, approve their version, submit outside CareerFlow, then explicitly confirm **Mark as applied**. Opening a link is not an application. No ATS submission, email send, LinkedIn send or mailbox write is implemented.

Policy stays UNKNOWN unless reviewed evidence supports it. A model suggestion cannot promote a restriction to VERIFIED. Known rolling limits, cooldowns, duplicates, expired/closed jobs, scarce-slot ranking and verified referral prerequisites remain outside model control. V2 strategy schemas constrain hard HOLD/SKIP/NEEDS_REVIEW decisions and supplied evidence IDs. A verified referral-before-apply requirement constrains REFERRAL_FIRST while outstanding; a heuristic preference for referral is advisory.

Manual uncertainty review permits acknowledgment of UNKNOWN_POLICY/INCOMPLETE_HISTORY only. The preview hash binds profile, job, current materials/version, policy and known history. Records stay unknown/incomplete; acknowledgment neither verifies policy nor erases restrictions. Known quota/cooldown/duplicate checks and invalid/future-history checks still apply at confirmation. Changed facts or materials invalidate the acknowledgment. The resulting manual decision is LOCAL and makes no extra model call.

Fixture confirmations are labeled FIXTURE with a MANUAL confirmation method. Real manual confirmations use MANUAL. V1 submissions remain a separate SANDBOX portal lifecycle.

Responses cancel follow-ups before event delivery. An opaque-reference outbox makes delivery durable. Normalized mailbox events are deduplicated, ambiguous matches require explicit assignment, and older decisive messages cannot overwrite newer application state. An unknown message type requires classification rather than an invented response.

## Verified V2 evidence and remaining proof

The approved safe report is `.local/live-v2/milestone-a/verification.json`. It records `milestone_a_complete: true` and overall `completed: true`, finished at **2:51 PM Pacific on December 11, 2026** (`2026-12-11T22:51:30.991271Z`).

| Check | Exact workflow and observed result |
| --- | --- |
| Live preparation | `cf-v2-c3a90c9b8d4d42eb9e6a629dc095f83d`: real Ramp Machine Learning Engineer posting, synthetic candidate, seven completed provider stages, actual Relate and compiled PDF; policy UNKNOWN, strategy NEEDS_REVIEW |
| Interrupted research | `cf-v2-6a41872333254d76b8f455bd078416d2`: committed `research_policy` reused after PID `18688` → `13084`, completed on `12708`; three checkpoint executions/two artifact reuses; original JD reference retained |
| Interrupted model result | `cf-v2-7e66e82cb7ce4222ad9d75a62129344f`: committed `analyze_fit` reused after PID `12708` → `10992`; two executions/one artifact reuse; no repeated paid fit |
| Referral waiting restart | `cf-v2-c3682dec52db431cb1689fec8064ba74`: PID `6872` → `1972`, same workflow resumed, referral RECEIVED, final INTERVIEWING |
| Duplicate mailbox event | Same referral workflow: two copies of one synthetic event produced exactly one history event and CANCELLED follow-up |

The initial fit reached its 900-token output cap and was fully accounted INVALID. The workflow blocked. An explicit revised V2 instruction and bounded 1,200-token cap let the same workflow complete a 423-output-token fit, reusing prior research/evidence. A later strategy validation failure was also accounted; its revised schema pins hard decisions and supplied evidence IDs. These were explicit corrected requests, not automatic retries. V1 prompts/cache entries were preserved.

The referral proof exposed a distinction between advisory referral preference and a real prerequisite. The completed synthetic scenario used an explicitly FIXTURE required-referral policy. The domain rechecks changed policy/history hashes before accepting approval and can reassess the same workflow. Do not retrofit this fixture rule onto a real employer or confuse it with an official live policy.

Reports record zero real ATS submissions and zero outbound messages. Keep real providers/runtime recovery distinct from synthetic lifecycle events. The full regression and core publication are complete. Sanitized public proof is in [V2 recovery](evidence/careerflow-v2-live.json), [V2 cloud metadata](evidence/careerflow-v2-cloud-metadata.json), [Gmail](evidence/careerflow-v2-gmail.json) and [discovery](evidence/careerflow-v2-discovery.json).

## Gmail: actual bounded reads

CareerFlow's local OAuth token has exactly `https://www.googleapis.com/auth/gmail.readonly`, separate from the Codex Gmail plugin. Profile access was verified earlier; the V2 request subsequently authorized bounded alert/response processing.

| Workflow | Observation |
| --- | --- |
| `cf-v2-9c32784d7ad542e8a363efcd4c9b97f3` | Ten relevant LinkedIn alert messages from seven days; 69 extracted opportunities; zero mailbox mutations/model calls |
| `cf-v2-2ca00c95a8ef4e74a9517ea48329d78f` | At most five response messages/seven days; four found/read, zero automatic matches, four review items; zero mailbox mutations/model calls |

Metadata is in `.local/integration-checks/gmail-v2-live.json`. Raw messages and match records remain private. Never publish subjects, sender addresses, bodies, tokens or candidate contact details. No message is marked read, modified, drafted or sent.

## Spending and provider isolation

**Never reset, delete, replace or relocate `.local/private/llm-budget.sqlite3` to obtain a new live budget.** It is repository-wide and independent of application data directories. Temporary ledgers are for offline/mocked tests only.

The completed V2 proof records **21 total attempts, $0.048032 accounted spend and zero unresolved reservations**, including two accounted invalid outputs. V2 added 20 attempts and $0.047198 over the earlier $0.000834 smoke. Milestone A's intermediate snapshot was six attempts/$0.016157; model recovery's intermediate snapshot was fifteen/$0.039545. This is the final core-harness checkpoint, not authorization for unrelated spending. Refresh metadata if later calls occur. Provider billing is authoritative; Firecrawl credits are separate.

The operational ceiling is $2.50, hard ceiling $3, per-request ceiling $0.05. `gpt-5.4-mini` uses reviewed rates, bounded input/output and no paid tools. SDK retries are disabled. Each call reserves a conservative ceiling before network access. Unknown outcomes/missing usage retain the reservation and block new paid calls until explicit billing reconciliation. Known-usage invalid output is charged and not automatically repeated. Safe diagnostics distinguish output length, schema, unknown evidence and deterministic constraint failures. Valid exact requests use the persistent cache.

Direct OpenAI uses `CAREERFLOW_OPENAI_API_KEY` and the official fixed endpoint. Nasiko router settings/prices are separate; direct Firecrawl has its own key. The hosted Nasiko researcher is model-free. Its deployment/traces do not verify Nasiko paid model routing.

## Verified hosted Nasiko research

Sanitized model-free agent `careerflow-research`, ID `839b3b98-c489-4596-885b-90cf4e66226f`, is deployed as `0.2.14`. Actual gateway search and scrape both returned one public result. Only those two Firecrawl operations are allowed; 41 other tools were blocked. The upload has exactly seven allowlisted files and no private resume, Gmail token, `.env`, runtime database or OpenAI credentials.

Native workflow `cf-v2-9e4e946e6018435c8f46400568858823` COMPLETED and consumed one UNVERIFIED Nasiko opportunity, retaining session `ses_036b0a44c0db4d799dbc712d3c51d4ee` and trace `39d9be2dac2048139414cdf9b469e566`. Diagrid independently confirmed its completed activity. The completed client result replayed from its persisted journal with zero CLI calls. Unknown requests block fresh invocation; reconciliation reads only the recorded session. Large CLI artifacts are recovered from full history without repeating research. This does not promise exactly-once provider billing. See [Nasiko setup and recovery](NASIKO.md), [product evidence](evidence/careerflow-v2-nasiko-product.json), [cloud metadata](evidence/careerflow-v2-nasiko-cloud.json), and the final observability status in [integration status](INTEGRATION_STATUS.md). Do not substitute direct Firecrawl success or manufacture an inbound `traceparent`.

Independent authenticated `nasiko observe session <id> --json` and `nasiko observe trace-detail <id> --json` reads verified all three search, scrape and product session/trace pairs. Each trace contains nine spans and matches its session. Recorded token/cost counters are zero because this agent is model-free; this does not mean Firecrawl credits are free. No dashboard permission or manual action is required. See [observability evidence](evidence/careerflow-v2-nasiko-observability.json) and [hosted verification](evidence/careerflow-v2-nasiko.json).

## Paths and restarting the existing workspace

| Ignored path | Purpose |
| --- | --- |
| `.env` | Existing private Dapr/provider settings; do not print |
| `.local/private/gmail/client_secret.json`, `token.json` | Authorized read-only Gmail configuration/token |
| `.local/private/resume/master.tex` | Unchanged private template |
| `.local/private/llm-budget.sqlite3` | Global ledger and model cache |
| `.local/private/v2/` | Default V2 directory without override |
| `.local/live-v2/milestone-a/` | Current owned live harness data and safe report |
| `.local/live-v2/milestone-a/v2-private/` | Current V2 store, graph, artifacts and outputs |
| `.local/integration-checks/gmail-v2-live.json` | Safe Gmail verification metadata |

The private directory uses restricted local permissions. Generated resumes, mailbox caches, databases and logs remain ignored by Git. Publish only an explicit metadata allowlist.

Reuse identity **`durable-agent`**, project **`default`**, organization **`puma-poggle-the-lesser`**. Do not create another identity or change `DAPR_APP_ID`. Only one live worker may use it, even on different ports. The final loaded worker is PID `14540`, launcher `18252`, on port `8010`, with crash injection disabled and the same data directories. The recovery proof ended under historical PID `1972`; inspect current state before relying on any PID. Stop only an owned CareerFlow/sample worker and preserve both data-directory settings. Do not use Uvicorn reload or multiple workers.

From the repository root:

```powershell
.\scripts\Setup.ps1
.\scripts\Test.ps1
# Explicit LOCAL orchestration; model mode is a separate setting:
$env:CAREERFLOW_LLM_PROVIDER = 'offline'
.\scripts\Start.ps1 -Local -Demo
```

To reopen the existing live V2 workspace after its previous owned worker stops:

```powershell
.\.venv\Scripts\python.exe scripts/resume_v2.py --check
.\.venv\Scripts\python.exe scripts/resume_v2.py
```

This requires existing nonempty state and the sole paid ledger, loads private connection settings without displaying them, rejects an occupied port, preserves the harness's 90-second demo timers and disables crash injection. It starts no demo or new workflow; native pending work resumes, subject to the existing budget and approvals. `-Local` on the separate Start script controls orchestration and does not itself disable a configured paid model. Normal referral waiting is 48 hours outside the demonstration configuration. The dashboard is `http://127.0.0.1:8010/v2`; API documentation is `/docs`.

The existing proof is complete; its resume command is retained for an explicitly needed continuation, not an instruction to rerun a successful paid demonstration. Once no competing worker exists:

```powershell
.\.venv\Scripts\python.exe scripts/live_v2_demo.py `
  --resume --data-dir .local/live-v2/milestone-a `
  --output .local/live-v2/milestone-a/verification.json `
  --port 8010 --max-output-tokens 1200 --keep-running
```

Do not run another harness while the current owner is still executing one. It records once-only crash markers after committed results; never retrofit/rearm a completed checkpoint to manufacture evidence. `--keep-running` leaves the final worker alive. Controlled exits require explicit demo/crash configuration and affect only that owned process.

## Preserved V1 proof and behavior

| Scenario | Workflow | Observed result |
| --- | --- | --- |
| A: scarce slot | `cf-ed322ca9f4f6450f90f83e9a385ad62f` | Two prior applications, three competing starts, two held roles, one new sandbox receipt |
| B: referral waiting restart | `cf-a72c1f013c314d1c802c664b07abc999` | PID `10520` → `10972`; same workflow resumed; assessment once |
| C: crash after acceptance | `cf-0b3f3a0747124d358a5b0eb52b865018` | PID `10972` → `23124`; two submission executions, one independent receipt, reconciled |
| Native timer expiry | `cf-97dfed97b77842f7ac10f84946d2bf08` | 20-second referral and follow-up timers expired; one receipt, no sends |

These completed checks remain separate from V2. Preserve [A/B/C](evidence/careerflow-live.json), [cloud histories](evidence/careerflow-cloud-history.json), [timer expiry](evidence/careerflow-timers.json), [verification](VERIFICATION.md) and existing screenshots. Browser QA covered discovery, approval, receipts, simulated interview response and cancelled follow-up. Generic quickstart IDs `crash-mxjfb7lcllew` and `crash-mxjfb7lcz6tn` are historical setup evidence, not CareerFlow runs.

V1 retains stable submission keys, independent receipts, transactional slot reservations, lookup-only uncertain-submission reconciliation, and explicit new `-review-N` IDs for reconsideration. Crash recovery retains its original ID. Do not rename/remove V1 definitions or history when extending V2.

## Code map and remaining work

| Files | Responsibility |
| --- | --- |
| `core.py`, `storage.py`, `workflows.py` | Preserved V1 domain, portal and Dapr/local orchestration |
| `v2.py`, `v2_storage.py` | Profiles/jobs/artifacts, consent, constraints, approvals, manual history, mail dedupe/outbox |
| `v2_workflows.py` | Reference-only versioned workflows and local replay runner |
| `v2_discovery.py`, `v2_mail.py`, `gmail_readonly.py` | Public sources and bounded local mail parsing |
| `llm.py`, `llm_budget.py` | Guarded providers, structured schemas, global budget/cache |
| `memory.py`, `providers.py`, `retrieval.py` | Actual Relate and explicit read-only research |
| `resume.py` | Local evidence ingestion, preserved template and rendering |
| `nasiko_research.py`, `deploy/` | Sanitized hosted public-research boundary/package |
| `v2_api.py`, `static/v2.*`, `api.py` | Product controls and local API |
| `scripts/live_v2_demo.py` | Real owned-process recovery harness and safe report |

Python modules above are under `careerflow/`. For continuation: inspect the published branch and current worker before making changes. The final code, evidence and handoff are on `codex/careerflow-v2`; the latest Git commit identifies the published increment. The complete regression, core publication/CI and additional public-source checks are finished. All four V2 recovery proofs should be preserved rather than rerun without need. Private model use still requires per-opportunity authorization. Real ATS automation, outbound communication and production multi-user security remain outside implemented scope.

Further context: [V2 status](V2_STATUS.md), [integration status](INTEGRATION_STATUS.md), [architecture](ARCHITECTURE.md), [verification](VERIFICATION.md), [demo](DEMO.md), [sponsors](SPONSORS.md), [source/license research](RESEARCH.md). Retain historical public evidence files when adding reports.
