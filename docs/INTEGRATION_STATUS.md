# Integration status

Updated December 11, 2026, Pacific. The latest post-submission increment completed native thirty-company acquisition, a corrected ten-job automatic shortlist, real referral-wait recovery and two newly approved private preparations. Snowflake and Pinterest each completed seven preparation stages and compiled a PDF; both remain NEEDS_REVIEW for human decisions. The shared OpenAI ledger records **43 attempts/$0.110305**, with zero outstanding reservations or unresolved requests. See the [latest results](AUTONOMOUS_RESULTS.md), [sanitized evidence](evidence/autonomous-verification.json) and [independent Diagrid metadata](evidence/autonomous-cloud-metadata.json).

The complete regression passed 626 tests in 300.20 seconds after routing, retrieval-repair and outbox changes. Subsequent focused checks cover final review repairs; published CI checks the final complete tree. Historical V1/V2/V3 checkpoints below remain preserved, including the recorded V2 submission and its successful CI.

## Verified capabilities and limits

| Integration | Verified scope | Remaining boundary |
| --- | --- | --- |
| Diagrid / Dapr V1 | A/B/C recovery and native referral/follow-up timer expiry; exact historical IDs in [verification](VERIFICATION.md) | Preserved independently of V2 |
| Diagrid / Dapr V2 | Real discovery/opportunity/mailbox workflows; seven-stage live preparation; committed research and paid fit reuse, referral-wait restart, duplicate-mail cancellation all passed | Fixture lifecycle events remain separate from real provider/runtime proof |
| Diagrid acquisition / referrals | Native `careerflow.discovery.v4` and `careerflow.referral.v1`; thirty-company acquisition, completed corrected ranking, same-ID/deadline referral restart and separate timeout/cancellation proof | The real-policy referral case stays RUNNING for NEEDS_REVIEW; the fully synthetic lifecycle completed |
| Embedded Neo4j Relate | Actual local graph retrieval of verified candidate evidence, contacts, policies and application relationships; live synthetic V2 run | Local protected projection, not cloud storage or transactional authority |
| Public employer sources | Greenhouse, Ashby and Lever adapters; live full-description reads from Airbnb, Anthropic, Ramp and Palantir reported in V2 verification | No ATS submissions; alerts/search hits are not employer-confirmed openings |
| Direct Firecrawl | Earlier real credential, public scrape and search checks; bounded public-research adapter used by V2 | Separate credentials/credits; direct success is not Nasiko gateway proof |
| Company policy | Reviewed official Google limit of three applications in a rolling 30-day window and 90-day same-job cooldown | Other company evidence stays UNKNOWN unless reviewed; no invented policy from an LLM |
| Direct OpenAI | Real `gpt-5.4-mini` synthetic verification and five separately approved private preparations across V3 and this increment; global accounting and committed-result reuse | Authorization remains bound to exact evidence packets; no blanket private-data permission or outbound action |
| CareerFlow Gmail OAuth | Exact `gmail.readonly`; profile connectivity plus bounded real alert and response reads | No send, draft-write, mark-read, delete or mailbox modification |
| Private resume | Unchanged local master, exact job-specific evidence approval and compiled private PDFs; the latest two preparations both completed | Preparation does not approve an application or outreach; private outputs remain local |
| Nasiko hosted researcher | Sanitized model-free agent deployed; actual gateway search/scrape and native Diagrid product consumption passed | Read-only public research only; numerical remaining hosting quota unavailable; trace evidence detailed below |
| Nasiko paid model router | Separate guarded configuration and mocked tests | No routed generation verified; direct OpenAI does not count as router usage |

LIVE, LOCAL, FIXTURE, MANUAL and SANDBOX describe distinct parts of the system. Real runtime/provider checks do not make synthetic lifecycle events real employer interactions. The LOCAL workflow runner is an explicit simulator.

## V2 workflow boundaries and private storage

V2 registers `careerflow.discovery.v2`, `careerflow.opportunity.v2` and `careerflow.mailbox.v2`. The opportunity stages are full JD retrieval, policy research, Relate evidence retrieval, model fit, strategy, resume preparation and outreach. Discovery and mailbox processing have separate persisted activities. Provider operations run in activities; waits use native timers/events.

The cloud boundary is an allowlisted envelope: `ok`, `run_id`, `status`, `result_ref`, `error_code`. Events carry opaque local references. Full job descriptions, private evidence, mail, drafts, model outputs and generated files stay in ignored local storage. A restart must preserve local data as well as the cloud workflow identity. Completed artifacts are reused by input hash, including across an explicit corrected-input reassessment.

V1 still uses its LangGraph assessment, transactional SQLite reservations and independent sandbox portal. Its workflow definitions/history and old proof files were not replaced by V2.

## Direct OpenAI and the shared development budget

Use `careerflow.llm.LLMService`; all paid paths pass the same persistent ledger. Direct OpenAI uses only `https://api.openai.com/v1`, its own `CAREERFLOW_OPENAI_API_KEY`, official SDK, zero SDK retries and no redirects or paid tools. Legacy `OPENAI_API_KEY` use requires explicit opt-in and an explicitly official base URL. It is never silently treated as a Nasiko key.

The reviewed model is `gpt-5.4-mini`, including reviewed snapshot `gpt-5.4-mini-2026-03-17`. Rates verified December 11, 2026 were $0.75 input, $4.50 output and $0.075 cached input per million tokens. Accounting deliberately ignores the cached-input discount. [Official model reference](https://developers.openai.com/api/docs/models/gpt-5.4-mini), [pricing](https://developers.openai.com/api/docs/pricing).

Structured operations cover fit/full-JD fit, strategy, exact-evidence material selection, public policy extraction and outreach evidence plans. Required/preferred qualifications cite exact JD excerpts. Full JDs remain intact; excessive requests block rather than silently truncate. Displayed qualification lists are selected highlights, not an exhaustive extraction. V2 hard strategy decisions and supplied evidence IDs are narrowed in JSON schema and validated again after generation. Model policy extraction is advisory and cannot set VERIFIED.

The fixed ledger is `.local/private/llm-budget.sqlite3`. Operational ceiling: **$2.50**. Hard ceiling: **$3.00**. Per-request cap: **$0.05**. Default output cap is 900; the explicitly reviewed live V2 harness uses at most 1,200, including reasoning. Input is bounded conservatively over the complete request. No automatic model escalation or retries are enabled.

A conservative reservation is committed before every paid call. Known usage settles success or invalid output. Unknown outcomes, missing usage and orphaned reservations retain their maximum and block further paid calls until billing evidence is reconciled. Exact successful inputs use a persistent cache. Changing application directories never resets spending. Temporary test ledgers are only for offline/mocked transports.

| Recorded checkpoint | Attempts | Accounted total | Unresolved |
| --- | ---: | ---: | ---: |
| Original synthetic smoke | 1 | $0.000834 | 0 |
| V2 first live preparation | 6 | $0.016157 | 0 |
| Committed-AI recovery checkpoint | 15 | $0.039545 | 0 |
| Completed four-scenario V2 harness | 21 | $0.048032 | 0 |
| Earlier V3 private-preparation checkpoint | 34 | $0.085955 | 0 |
| Latest autonomous increment, both new preparations complete | 43 | $0.110305 | 0 |

The latest increment added **nine attempts/$0.024350** over the 34-attempt baseline. Outstanding model reservations and unresolved model requests are both zero. OpenAI accounting does not include Firecrawl or Hunter charges; their independent journals are described below.

The harness finished at `2026-12-11T22:51:30.991271Z` (2:51 PM Pacific). Its increment was twenty attempts/$0.047198 over the original smoke; the total includes two fully accounted invalid outputs. No reservation is unresolved. This is the final core-harness checkpoint; later calls must be accounted separately. Provider billing remains authoritative; Firecrawl credits are separate.

The first V2 fit hit its 900-token limit: $0.005562 was fully accounted as INVALID. Explicitly revised instructions and a bounded cap produced a valid 423-output-token fit in the same workflow. A later strategy failure was also accounted before a constrained-schema correction. Safe diagnostic codes include `OutputLength`, `SchemaValidation`, `UnknownEvidence` and `DeterministicConstraint`; no source/response contents are included in these diagnostics. V1 prompts/cache identities were preserved.

## Private evidence authorization and local materials

Private import alone authorizes no model transmission. Each opportunity exposes a minimized evidence packet, destination, profile version and payload hash. Approval binds the exact packet and public job version. Names, contact details, raw TeX, source spans, file paths and mail are excluded. A changed profile/job invalidates consent; a changed material version invalidates application approval. Private evidence cannot use Nasiko routing. The completed private preparations used their separately approved packets; no other use of the private profile is authorized by those approvals.

New V3 preparations use job-specific Relate retrieval to select at most eight verified facts, with exact packet review before transmission. Legacy workflows retain their original evidence-selection behavior. The earlier fourteen-fact V2 size check (14,260/16,000, zero transmission) is a historical input-bound check, not the current selection algorithm. Longer descriptions or context still block safely rather than being silently truncated.

Resume preparation selects exact verified source claims. Local rendering preserves the master design; compatibility guards affect the derivative, not the master. Tectonic runs in untrusted mode with fixed arguments, no shell escape and restricted inherited settings. Compilation failure retains source and a private log. Synthetic and private compilation evidence are recorded separately. The latest Snowflake and Pinterest preparations each have a compiled private PDF; the public synthetic example never exposes either private output.

Screening answers are enriched locally. Experience comes from verified claims; relocation from stated preferences. Work authorization, citizenship, sponsorship and salary are not inferred. Outreach remains a draft. If the model returns no plan but a verified contact exists, a grounded local referral fallback is explicitly labeled; it is not represented as model-authored wording or another model request.

## Gmail live batch verification

CareerFlow's own local OAuth token is independent of the Codex Gmail plugin and has exactly `https://www.googleapis.com/auth/gmail.readonly`. Earlier profile-only connectivity was verified at `2026-12-11T21:56:21.716948Z`. The V2 request then authorized bounded alert and response ingestion.

| Batch | Workflow | Actual scope/result |
| --- | --- | --- |
| LinkedIn alerts | `cf-v2-9c32784d7ad542e8a363efcd4c9b97f3` | Ten relevant messages from seven days; 69 extracted job records; checked at `2026-12-11T22:35:11.524323Z` |
| Application responses | `cf-v2-2ca00c95a8ef4e74a9517ea48329d78f` | Limit five/seven days; four found/read, zero automatic matches, four review records; checked at `2026-12-11T22:35:13.757611Z` |

Both completed native workflows with zero mailbox mutations and zero model calls. Metadata is in ignored `.local/integration-checks/gmail-v2-live.json`. No raw subject, sender, body, token or private evidence is public.

Messages are parsed locally, normalized and deduplicated by stable IDs. Ambiguous matches require explicit user assignment; unknown classifications are not invented. Response cancellation is committed before event delivery. A persistent outbox transfers only opaque references. Decisive responses respect timestamp ordering so an older rejection cannot replace a newer offer. Read-only access does not enable send/draft/modify endpoints.

## Public retrieval routes and Nasiko

`RetrievalClient` supports explicit direct/gateway/disabled routes. Its generic `auto` selects a configured gateway first, otherwise a configured direct key; partial configuration fails. Authentication, authorization, timeout or execution errors never silently switch providers. The V2 application explicitly uses independent direct Firecrawl for ordinary public research and a separate hosted-research boundary for Nasiko.

Direct Firecrawl uses `https://api.firecrawl.dev/v2`. Earlier real checks verified one public `example.com` scrape and one one-result search at `2026-12-11T21:41:49.000772Z`; their recorded times were 594.16 ms and 414.76 ms. These are historical observations, not latency guarantees or Nasiko proof. [Credit usage](https://docs.firecrawl.dev/api-reference/endpoint/credit-usage), [search](https://docs.firecrawl.dev/api-reference/endpoint/search), [scrape](https://docs.firecrawl.dev/api-reference/endpoint/scrape).

Additional native V2 discovery checks completed: `cf-v2-ce353bf494ae48628c5d93eb8305f9d6` returned three UNVERIFIED startup-search records through direct Firecrawl; `cf-v2-651e6b63ea6b43898bf347b1861e9a56` returned one OPEN_VERIFIED manual-URL/employer result and deduplicated it to the existing Ramp posting with both Ashby/manual provenance. Safe local metadata is `.local/integration-checks/v2-additional-discovery.json`. Model spending remained $0.048032.

The isolated hosted agent is `careerflow-research`, ID `839b3b98-c489-4596-885b-90cf4e66226f`, running version `0.2.14`. The CLI is authenticated, deployment succeeded, and initialized gateway discovery and actual Firecrawl search/scrape passed. Only those two operations are permitted; 41 other Firecrawl tools were blocked. Its seven-file archive contains no candidate files, Gmail tokens, environment files, runtime databases or direct OpenAI credentials. The local CLI boundary uses its own login and a restricted inherited environment. Deployment demonstrates capacity for this agent; numerical remaining hosting quota is unavailable.

Public search returned one document in 1,414.84 ms, session `ses_f56cc71d278c4b159f7031fada16a187`, trace `28b81271b6af48a99d26e9714d0f61d0`. Public scrape returned one document in 546.83 ms, session `ses_423f2c33b9e1451aa2f06689d269067c`, trace `d4ab3d9c2ae54d08be6da5eaae29d41f`. Scrape output was recovered from its complete saved session history after CLI display truncation; the tool was not repeated. A no-credit capabilities invocation verified the corrected session-preallocation/history path.

CareerFlow consumed one hosted job result in native workflow `cf-v2-9e4e946e6018435c8f46400568858823`, COMPLETED, session `ses_036b0a44c0db4d799dbc712d3c51d4ee`, trace `39d9be2dac2048139414cdf9b469e566`. Diagrid independently confirmed its search activity and completion in 2.609 seconds. The result remains UNVERIFIED until employer confirmation. Completed-request replay reused the same session/result with zero new CLI calls. Unknown outcomes block new invocation; reconciliation is lookup-only. This is client replay protection, not exactly-once gateway billing. See [product evidence](evidence/careerflow-v2-nasiko-product.json), [Diagrid metadata](evidence/careerflow-v2-nasiko-cloud.json), and [setup/recovery](NASIKO.md). No hosted model calls or private uploads occurred. Nasiko paid model routing remains separately unverified.

Independent authenticated `nasiko observe session <id> --json` and `nasiko observe trace-detail <id> --json` reads verified all three search, scrape and product session/trace pairs. Each trace contains nine spans and matches its session. Recorded token/cost counters are zero because this agent is model-free; this does not mean Firecrawl credits are free. No dashboard permission or manual action is required. See [observability evidence](evidence/careerflow-v2-nasiko-observability.json) and [hosted verification](evidence/careerflow-v2-nasiko.json).

Gateway execution requires the actual authorized inbound flow context. Do not fabricate `traceparent`, substitute a direct API response, or treat local logs as hosted trace proof. [A2A contract](https://docs.nasiko.com/build/a2a), [deployment](https://docs.nasiko.com/build/deploy), [MCP integration](https://docs.nasiko.com/build/mcp/agent-integration), [sessions/traces](https://docs.nasiko.com/dashboard/sessions-and-traces).

## Relevant configuration and assets

| Setting/path | Purpose |
| --- | --- |
| `DAPR_APP_ID=durable-agent` | Existing identity in project `default`, organization `puma-poggle-the-lesser` |
| `CAREERFLOW_V2_DATA_DIR` | Local V2 artifacts/SQL/graph override; default `.local/private/v2` |
| `CAREERFLOW_LLM_PROVIDER` | Explicit `offline`, `openai`, `nasiko`; default remains offline outside the live harness |
| `CAREERFLOW_OPENAI_API_KEY`, `CAREERFLOW_OPENAI_MODEL` | Direct model configuration |
| `NASIKO_ROUTER_*` | Separate endpoint/key/model plus explicitly reviewed upper-bound prices |
| `FIRECRAWL_API_KEY` | Independent direct retrieval |
| `MCP_GATEWAY_URL`, `MCP_GATEWAY_TOKEN` | Separate gateway route and its authorization |
| `.local/private/gmail/client_secret.json`, `token.json` | Private CareerFlow OAuth configuration/token |
| `.local/private/resume/master.tex` | Private unchanged source |
| `.local/private/llm-budget.sqlite3` | Global model budget/cache; never reset for live work |

The current live V2 directory is `.local/live-v2/milestone-a/v2-private`, separate from V1 runtime files. The current safe harness report is `.local/live-v2/milestone-a/verification.json`. Private files use restricted local permissions and remain ignored by Git. Never print or publish credentials, provider cache contents, candidate facts or mailbox records.

## Evidence and test scope

Preserve existing [V1 A/B/C](evidence/careerflow-live.json), [cloud histories](evidence/careerflow-cloud-history.json), [native timers](evidence/careerflow-timers.json), [provider smoke metadata](evidence/integration-checks.json), screenshots and historical verification. The original OpenAI smoke used 469 input/107 output tokens; its fresh-process duplicate used cache at zero additional cost.

The historical V2 regression passed **311 tests in 102.69 seconds with no skips**. The earlier 237-test run is another historical V2 checkpoint. Targeted checks cover full-JD source quotes, exact private consent, actual Relate, cached activity reuse, schema-constrained strategy/evidence, review/approval invalidation, quota concurrency, manual uncertainty acknowledgment, mailbox deduplication/order/cancellation, HTTP product flows and hosted adapter boundaries. Three subsequent focused policy-change/local-outreach/empty-mail-JD checks also passed. These offline/mocked checks are separate from actual live results. Core commit [`99aea55`](https://github.com/Harshvardhan-Garude/CareerFlow/commit/99aea55) is pushed and [GitHub Actions run 48893332824](https://github.com/Harshvardhan-Garude/CareerFlow/actions/runs/48893332824) succeeded for `99aea55d86475fd79c81e79ab29cd92e9e95030e`. Hosted tool execution, sessions/traces, product consumption, all four V2 recovery scenarios and the additional native public-source checks are complete.

Sanitized V2 evidence: [recovery](evidence/careerflow-v2-live.json), [cloud metadata](evidence/careerflow-v2-cloud-metadata.json), [Gmail](evidence/careerflow-v2-gmail.json), [discovery](evidence/careerflow-v2-discovery.json). Historical reports were retained.

See [HANDOFF.md](HANDOFF.md) for continuation commands and exact current/historical workflow IDs, [V3_STATUS.md](V3_STATUS.md) and [autonomous results](AUTONOMOUS_RESULTS.md) for the active increment, and [VERIFICATION.md](VERIFICATION.md) for measured verification.


## Earlier V3 post-submission checkpoint — December 11, 2026 Pacific

- **Diagrid:** native V3 discovery processed an imported public capture into eight verified shortlisted jobs in 14 activities, workflow `cf-v3-discovery-7e89e6b40bdb4554b35dff4e288f2eb3`. The original four public ATS fetches occurred before import; they were not native activity calls. V3 mailbox batches also completed on the same `durable-agent` identity. Existing V1/V2 history remains intact.
- **Relate:** job-specific graph retrieval selected eight verified facts for each of three explicitly approved private packets. Public professional proposals are separate from known referral relationships.
- **Nasiko / Firecrawl:** three fresh hosted sessions/traces were checked; one official careers-scrape session is consumed by the main application's company-research import. Direct Firecrawl remains a separate labeled retrieval route. See NASIKO.md and PRODUCT_RESULTS.md for source separation and limits.
- **OpenAI:** three private preparations ran only after exact packet approval, using the original global ledger. A metadata-only job refresh triggered a new exact approval before Palantir continued. Lifetime accounted cost is $0.085955 across 34 attempts; the V3 delta is 13 attempts/$0.037923, with zero unresolved outcomes. No ledger reset occurred.
- **Gmail:** seven-day bounded read-only imports processed cached bodies for 10 job-alert receipts (55 extracted opportunities) and four application-related receipts requiring review. Zero confirmed matches, mailbox mutations or model calls. These totals are not proof of complete application history or 55 newly verified employer postings.
- **Daily scheduling:** configured implementation and local tests only; disabled and not live verified. No existing ChatGPT automation was changed.

PDF status, final tests, publication and preservation checks are recorded in the current V3 status and product results documents.

## Autonomous discovery and referrals checkpoint — December 11, 2026 Pacific

This is a post-submission increment on `codex/careerflow-v3`. The V2 submission and historical evidence above are preserved. The corrected shortlist, native referral recovery and both new private preparations are complete. Preparation completion is distinct from application eligibility or a completed employer interaction.

| Integration | Measured result and boundary |
| --- | --- |
| Diagrid acquisition | `careerflow.discovery.v4` executed the original acquisition as `cf-v4-discovery-af4de94f63c64a9397273be04aa1cb6a`, with 65 activities. Source acquisition is now part of the durable workflow rather than a manually curated import. |
| Corrected ranking | `cf-v4-discovery-fdaec1d7f61249b0afd12bd7be6ed82f` completed with ten automatically shortlisted jobs, using 26 saved employer-verification results from thirty selected candidates. It made zero new provider calls. This is a deliberate saved-evidence rerank, not a new acquisition or same-ID crash recovery claim. |
| Employer watchlist | All 30 companies attempted: seven successful, nine partial, eight blocked, three failed and three unsupported. Partial or inaccessible sources remain explicit; these counts do not establish complete coverage of all company openings. |
| Simplify | 18,048 source records, 3,072 active records, and 129 fresh active listings in the 0d/1d/2d window. Freshness is source evidence; employer availability still requires verification before recommendation. |
| Direct Firecrawl request journal | The bounded acquisition-fallback journal recorded 29 reservations: 24 completed and five unresolved. This is one journal's checkpoint, not total increment/lifetime Firecrawl requests or measured credits; separate direct research, later preparation retrieval and hosted gateway operations are excluded. Unresolved journal entries are retained without blind repetition. |
| Hunter | Free account verified; three targeted lookups used three shared credits, balance 50 to 47. All returned `ACCEPT_ALL`: one found and two inferred. The initial three-attempt allowance is consumed. A restarted provider reused a completed result with zero network calls. |
| Neo4j Relate | Three sourced public professional proposals were consumed and ranked through actual Relate. The observed relationship projection contained 133 nodes and 151 relationships. These totals describe the projection, not 133 newly discovered contacts. |
| Nasiko | Two new hosted public research operations have independently verified session/trace pairs, with 12 and nine spans. Their evidence is retained with the local contact proposals. No private mailbox, resume or professional email data was uploaded. |
| OpenAI | Same global ledger, now 43 attempts/$0.110305 accounted; increment nine attempts/$0.024350. Zero outstanding reservations and unresolved model requests. Operational/hard ceilings remain $2.50/$3, with a $0.05 request cap. Private calls remained within the explicitly approved evidence scope. |
| New private preparations | Snowflake `cf-v2-4e16d43b063e4b7db4e92b7df58c6577` and Pinterest `cf-v2-346e98fb2dd94cb9afe016e913d37d3d` each completed seven stages and compiled a PDF. Fit scores 84 and 78 are assessments, not hiring probabilities. Both strategies remain NEEDS_REVIEW; no application or message was sent. |
| Professional Gmail history | Explicitly approved Ramp and Palantir scope: preceding 90 days, at most five messages per company. Both searches returned zero messages; no bodies were fetched in these checks. The existing four ambiguous receipts were separately reviewed locally and still have zero sufficiently supported associations. No automatic history confirmation occurred. |

`careerflow.referral.v1` separates research, graph contact retrieval, optional explicitly bounded Hunter lookup, strategy, existing materials and unsent draft activities. Review and confirmation that the user actually sent outreach precede the durable referral wait. Response or timeout causes reassessment; closure and application responses cancel unnecessary follow-ups.

Fresh native proof used `cf-referral-0cd9ae0714e748b5a01cfd8a30965c21`: worker PID 6820 → 13084 preserved the same workflow ID, deadline and six completed stage references, including the committed Hunter result. Hunter attempts remained three. The simulated referral response correctly reached NEEDS_REVIEW under the real company's unknown policy; its native workflow remains RUNNING for review. Separate fixture workflow `cf-referral-d623769935e54afc8298e3400054609a` completed after timer expiry, simulated manual application and duplicate response input: two inputs produced one processed event, final INTERVIEWING and follow-up CANCELLED. These accelerated synthetic actions are not real outreach, applications or interviews. See [aggregate recovery evidence](evidence/autonomous-verification.json) and [native statuses](evidence/autonomous-cloud-metadata.json).

Pinterest's preparation exposed an adapter mismatch between official Greenhouse discovery and a broad careers-page scrape. Reviewed employer mappings now route preparation to the same official API with host/job identity checks. An audited retrieval revision preserved the earlier artifact and refreshed only the blocked retrieval; legacy cache keys remain unchanged. The restored transmitted facts matched the originally approved packet, with only an internal job-hash change. This correction neither broadened consent nor reset the shared budget.

The private dashboard exposes contact provenance, Hunter verification categories, referral next actions and evidence-based mailbox association suggestions. Suggestions remain unconfirmed. Historical application confirmation is explicit and deduplicates against stored and profile history before affecting quota counts. The synthetic demo does not read these private records. LinkedIn CSV ingestion is implemented locally with minimal fields, but no real export was supplied. Schedules remain disabled; no unattended paid provider use is enabled.

Current local evidence includes `.local/autonomous/discovery-original-private.json`, `.local/autonomous/contacts-consumed-private.json`, `.local/autonomous/history-match-review.json` and the Hunter, relationships and public-contact subdirectories. These are ignored private artifacts, not files to publish. See [Hunter details](HUNTER.md), [hosted research evidence](NASIKO.md), [referral semantics](REFERRAL_LIFECYCLE.md), [autonomous results](AUTONOMOUS_RESULTS.md) and the [verification record](VERIFICATION.md). No outbound messages or real applications were sent.
