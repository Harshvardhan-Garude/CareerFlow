# Verification report

Verified December 11, 2026. This report distinguishes native cloud execution, actual local integrations, fixture behavior and unverified optional adapters. No real job application, email, referral request or LinkedIn message was submitted.

## V2 live integration and recovery

The V2 core milestone is published as [`99aea55`](https://github.com/Harshvardhan-Garude/CareerFlow/commit/99aea55d86475fd79c81e79ab29cd92e9e95030e) on `codex/careerflow-v2`. Its [GitHub Actions run passed](https://github.com/Harshvardhan-Garude/CareerFlow/actions/runs/48893332824). The complete local suite passed **311 tests in 102.69 seconds, with no skips**. Later focused checks cover reviewed privacy and event-deduplication fixes; these tests are separate from live provider evidence.

The first real public opportunity completed full JD retrieval, policy research, actual Relate evidence queries, direct OpenAI fit/strategy/materials/outreach planning and LaTeX/PDF generation. Synthetic evidence was used for all paid verification. The private resume was ingested locally and remains unauthorized for external model use. The derived synthetic PDF and local dashboard were visually inspected.

The automated V2 proof finished at `2026-12-11T22:51:30.991271Z` (2:51:30 PM Pacific):

| Scenario | Workflow instance | Result |
| --- | --- | --- |
| Interrupted public research | `cf-v2-6a41872333254d76b8f455bd078416d2` | Worker 18688 to 13084; original research artifact reused. Preparation completed under 12708 after a separately accounted strategy validation correction. |
| Interrupted paid AI result | `cf-v2-7e66e82cb7ce4222ad9d75a62129344f` | Worker 12708 to 10992; committed real fit result reused, one paid fit request for this scenario. |
| Referral waiting restart | `cf-v2-c3682dec52db431cb1689fec8064ba74` | Worker 6872 to 1972; same workflow resumed and completed with a synthetic interview response. |
| Duplicate recruiter event | Same synthetic lifecycle | Two copies produced one history event and a cancelled follow-up. |

Public opportunities completed preparation and remain RUNNING at human review. The referral/mail scenario is a COMPLETED synthetic lifecycle. It does not represent an actual application or sent referral. The synthetic policy explicitly requires a confirmed referral, so the known prerequisite is enforced independently of the model's heuristic preference.

The original global budget ledger recorded **$0.048032**, 21 attempts and zero unresolved reservations. V2 added $0.047198 across 20 attempts. Two invalid outputs were fully accounted and blocked: one reached its output cap; one failed fact/strategy validation. Corrected, bounded requests used narrower schemas. Completed paid outputs were not repeated during crash recovery. Exact token counts, costs, artifact references, PIDs and activity attempts are in [V2 live evidence](evidence/careerflow-v2-live.json).

Independent Diagrid connector reads confirmed these activity histories and the completed synthetic lifecycle. Payloads are withheld by the organization's metadata-only sharing setting; they are not absent. The history verification status is unsigned. Local envelope tests establish that application inputs/results contain only opaque references and safe status fields. See [cloud metadata](evidence/careerflow-v2-cloud-metadata.json).

Additional real checks:

- Greenhouse/Ashby/Lever adapters retrieved three full, open-verified public descriptions from each of four companies: [discovery evidence](evidence/careerflow-v2-discovery.json).
- Native startup discovery `cf-v2-ce353bf494ae48628c5d93eb8305f9d6` completed with three direct Firecrawl results, correctly UNVERIFIED: [additional discovery evidence](evidence/careerflow-v2-additional-discovery.json).
- Native manual URL import `cf-v2-651e6b63ea6b43898bf347b1861e9a56` completed with the existing Ramp opportunity, OPEN_VERIFIED with Ashby/manual provenance and no duplicate job.
- Direct Firecrawl policy search and scrape retrieved Ramp's official applicant privacy notice. That page did not establish hiring restrictions, so the policy remains UNKNOWN.
- Native Gmail alert discovery read ten relevant messages from seven days and extracted 69 opportunities. Response ingestion read four scoped messages, placing all four in matching review. Zero mailbox modifications, sends or model calls occurred: [Gmail evidence](evidence/careerflow-v2-gmail.json).

Hosted Nasiko verification is tracked independently in [the integration report](INTEGRATION_STATUS.md) and [Nasiko setup](NASIKO.md). Direct OpenAI or direct Firecrawl does not establish hosted gateway integration.

Independent authenticated `nasiko observe session <id> --json` and `nasiko observe trace-detail <id> --json` reads verified all three search, scrape and product session/trace pairs. Each trace contains nine spans and matches its session. Recorded token/cost counters are zero because this agent is model-free; this does not mean Firecrawl credits are free. No dashboard permission or manual action is required. See [observability evidence](evidence/careerflow-v2-nasiko-observability.json) and [hosted verification](evidence/careerflow-v2-nasiko.json).

## Automated tests

The original MVP complete-suite run passed **78 tests in 14.87 seconds, with no skips**. No skipped integration test is counted as passed. This comprises domain invariants, workflow behavior, providers/memory and API flows; actual live checks below were run separately.

The published commit `e5f3e1d` also passed [GitHub Actions on Ubuntu with Python 3.12](https://github.com/Harshvardhan-Garude/CareerFlow/actions/runs/48874167133), including locked dependency installation and the complete offline test suite. Cloud crash tests remain separate from CI.

Coverage includes:

- Rolling 30-day boundaries, cooldown equality, mixed-case company identity, rejected applications and incomplete/future history.
- Deduplication, competing-role ranking and concurrent reservations for a last available slot.
- Evidence validation, known-contact drafts, approval enforcement and profile/job/draft changes.
- Concurrent repeated submissions, portal payload-key conflicts, crash receipt recovery, uncertain outcomes and persistent state.
- Referral event/timeout branches, repeat events, worker restarts, response cancellation and the timer/response race.
- Actual Relate relationship queries, persistence across reopen, concurrent callers and stale projection replacement.
- Provider parsing, explicit unavailable modes, policy cache/failure behavior and metadata-only optional model telemetry.
- HTTP flow, repeated starts, draft/profile review and local browser controls.

The provider/memory subset passed **14 tests** against the actual local Relate engine and mocked HTTP providers. The unchanged preferred starter passed **34 tests** before product implementation; the original official quickstart passed **10 tests**. Those historical counts are separate from CareerFlow’s suite.

## Real CareerFlow Diagrid run: A/B/C passed

The automated live run started at `2026-12-11T20:46:56.890273Z` and finished at `2026-12-11T20:47:40.363442Z` (approximately 12:47 PM Pacific). It used real Diagrid workflow execution, synthetic candidate/jobs and the independent sandbox portal. Model calls: **0**. Model token usage: **unavailable**, not estimated.

| Scenario | Workflow instance | Observed result |
| --- | --- | --- |
| A — strategic application limit | `cf-ed322ca9f4f6450f90f83e9a385ad62f` | Three jobs started concurrently; two held; one new submission; two prior fixture submissions; total respects limit three |
| B — referral waiting restart | `cf-a72c1f013c314d1c802c664b07abc999` | PID `10520` → `10972`; same instance; assessment executed once; referral event received; workflow completed |
| C — crash after sandbox acceptance | `cf-0b3f3a0747124d358a5b0eb52b865018` | PID `10972` → `23124`; submit activity attempts **2**; portal submissions **1**; receipt reconciled; workflow completed |

For C, the first worker recorded `controlled_crash_after_portal_acceptance` at `20:47:29.801155Z`. The replacement worker recorded `receipt_reconciled` at `20:47:38.461042Z`. It used the original receipt `sandbox-402093bbbdf300552bcb` and the original stable request key. No replacement workflow was started for recovery.

Completed evaluation/preparation activity results survived the restarts. A and C also processed simulated interview responses, ending INTERVIEWING with follow-up CANCELLED. The workflow runtime reported COMPLETED for all three displayed instances.

The runner output includes HTTP timings, worker generations, workflow IDs, activity timelines and receipts. Public evidence is in [evidence/careerflow-live.json](evidence/careerflow-live.json). The Diagrid control plane independently confirmed all three runs completed with actual named Dapr activities, TimerCreated events and external events; compact metadata is in [evidence/careerflow-cloud-history.json](evidence/careerflow-cloud-history.json). No connection token, private environment file or generated database is included.

## Timer-specific live verification

Native persisted timers were separately exercised against Diagrid. Workflow `cf-97dfed97b77842f7ac10f84946d2bf08` used a 20-second referral timer, reached TIMED_OUT without a referral event, then proceeded after approval. Its native 20-second follow-up timer reached DUE and produced a draft, with exactly one sandbox receipt and no outbound messages. This run completed at `2026-12-11T12:51:35.357964-08:00`. Evidence: [evidence/careerflow-timers.json](evidence/careerflow-timers.json). Offline timer tests remain a separate test category.

## Browser and API verification

The local dashboard was exercised through discovery, opening a job, starting its workflow, reviewing materials, approving a sandbox application, inspecting the receipt, submitting a simulated interview response and observing follow-up cancellation. This browser pass used the explicitly labeled LOCAL runner; the separate A/B/C run above establishes real Diagrid behavior.

The dashboard was then switched to LIVE Diagrid with the verified A/B/C data. The browser showed three interviewing applications, two held roles, canceled follow-ups and the reconciled receipt. No browser console errors were observed. Screenshots: [overview](screenshots/overview.jpg), [job detail](screenshots/job-detail.jpg), [tracker](screenshots/tracker.jpg).

Profile editing invalidates approval, and the API/UI includes material regeneration for the next review. The application exposes source URLs, policy status, mode labels and workflow audit detail. Explicit reconsideration and lookup-only reconciliation controls are implemented and covered by the final tests. Reconsideration starts a new `-review-N` deliberation after corrected information; recovery preserves the original ID. Reconciliation never creates a new submission and keeps missing/mismatched receipts uncertain.

## Live read-only providers

- Greenhouse: a read-only Anthropic board request returned five full descriptions of 7,347–12,136 characters. Stable source URLs and content lengths are recorded in [evidence/provider-live-check.json](evidence/provider-live-check.json).
- Google official policy: fetched and verified at `2026-12-11T20:41:03.718321Z`. The source supported three applications in a rolling 30-day window and 90 days before applying to the same job again. Referral-before-application ordering remains unknown. [Official source](https://support.google.com/googlecareers/answer/6095391).
- These checks retrieved public data only. No ATS submission endpoint was called.

## What is real, simulated or unfinished

| Capability | Status |
| --- | --- |
| Diagrid activity persistence, restart recovery and external events | LIVE verified with CareerFlow A/B/C |
| Native durable timers | LIVE referral and follow-up expiry verified, in addition to waiting-state restart recovery |
| LangGraph assessment and deterministic constraints | LOCAL implemented and tested; no live LLM call |
| Neo4j Relate | Actual LOCAL embedded engine, persisted and queried |
| Greenhouse and official Google policy reads | LIVE read-only verified |
| Candidate, contacts, fixture opportunities and synthetic employer policies | FIXTURE |
| Application submission and recruiter/referral events | SANDBOX |
| Nasiko-compatible router and read-only MCP adapters | Implemented/mocked tests; unwired normal flow, no hosted verification |
| Gmail | Local read-only OAuth/profile connectivity verified; mailbox search/response processing not implemented |
| LinkedIn or real ATS integration | Not implemented |
| Production identity, multi-user authorization, hosted deployment | Not implemented |

## Reproduce

```powershell
.\scripts\Setup.ps1
.\scripts\Test.ps1
# Requires the configured private .env and no other worker under the same identity:
.\.venv\Scripts\python.exe scripts/live_demo.py
```

The script’s default output is an ignored run directory. A new successful run must independently assert the same invariants; the historical result is not a substitute for a failed or skipped new run.

## Provider and private-asset increment

The updated complete suite passed **168 tests in 41.73 seconds with no skips**. The added budget/provider checks cover hard and operational spending limits, atomic concurrent reservations, real-process orphan reservations, missing/invalid usage, structured output/evidence validation, cache reuse after restart, missing credentials, no route fallback and read-only Gmail setup. Earlier product recovery evidence remains valid and separate; it was not rerun to imply an integrated LLM workflow.

One real direct OpenAI request used `gpt-5.4-mini`: **469 input tokens, 107 output tokens, conservative estimated cost $0.000834**. An identical request in a fresh process used the persistent cache: paid attempts stayed at one and incremental cost was zero. No outstanding reservation remained. Direct Firecrawl returned a public example.com page and one public search result. These live checks used synthetic/public input only.

Nasiko gateway configuration and hosted invocation are absent and explicitly unverified. After Google consent, CareerFlow's local OAuth token passed the live profile connectivity check at `2026-12-11T21:56:21.716948Z`, with exactly `gmail.readonly` scope. The request selected only `historyId`; its response body was not parsed or persisted. No message search/read, send, draft or mailbox-change request was made. The connected Codex Gmail plugin had independently passed a separate profile check.

Private OAuth/resume files were moved with content-hash verification and restricted ACLs; the new Gmail token also has access restricted to the current Windows user and SYSTEM. All remain ignored by Git and absent from model/retrieval inputs. The live dashboard reported Gmail `LIVE_VERIFIED` after the check. No model call was made during Gmail verification: accounted spending remains $0.000834, one paid attempt and zero outstanding reservations. This follow-up updated documentation/evidence without rerunning the already-passing 168-test code suite. Public metadata: [integration-checks.json](evidence/integration-checks.json). Full status: [INTEGRATION_STATUS.md](INTEGRATION_STATUS.md).
