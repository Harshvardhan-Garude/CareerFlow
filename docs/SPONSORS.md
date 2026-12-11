# Integrations and execution modes

Updated December 11, 2026. CareerFlow V2 integrates public research, actual Relate evidence, guarded model reasoning, local material generation and read-only Gmail inside real durable workflows. V1 and its sandbox recovery evidence remain available. Selecting a live provider does not silently fall back to fixtures. SQLite owns transactional state, approvals and history; relationship memory is a rebuildable projection.

| Integration | Implementation | Verified scope |
| --- | --- | --- |
| Diagrid / Dapr | Real versioned discovery, opportunity and mailbox workflows, separate provider activities, native timers/events and reference-only cloud payloads | V1 A/B/C and native timer expiry preserved; V2 live preparation, committed research/model recovery, referral-wait restart and duplicate-mail cancellation all passed |
| LangGraph | Preserved V1 deterministic candidate/job assessment graph inside workflow activities | Explainable heuristic scoring; V2 reuses domain rules and adds guarded provider stages without claiming every V2 operation runs through LangGraph |
| Neo4j Relate | Embedded `relate-db==1.5.0`, persisted file, graph traversal for candidate evidence, known contacts, company policies and applications | Actual engine tests passed for persistence across reopen, relationship queries, concurrent callers and refreshed projections |
| Employer job APIs | Read-only Greenhouse, Ashby and Lever adapters, full descriptions, canonical URLs and stable company/requisition deduplication | Live employer descriptions from Airbnb, Anthropic, Ramp and Palantir; manual Ramp URL deduplicated to the existing open-verified job. Historical five-description Anthropic read retained |
| Official company policy | Cached source verification, dated evidence and conservative parsing | Google's official source verified live at `2026-12-11T20:41:03.718321+00:00`: three applications per rolling 30 days, same-job reapplication wait of 90 days |
| Direct OpenAI | `LLMService`: official endpoint, bounded structured fit/strategy/material/outreach results, evidence validation and shared persistent budget | Actual V2 synthetic reasoning and committed-result recovery; 21 attempts/$0.048032 total, including two accounted invalid outputs, zero unresolved reservations; private model use remains unauthorized |
| Direct Firecrawl | `RetrievalClient`: public read-only search/scrape with its own direct key | Historical credential/scrape/search checks passed; a native V2 startup-discovery workflow returned three UNVERIFIED public results; no candidate data used |
| Nasiko hosted research / MCP | Separate sanitized model-free `careerflow-research` agent, A2A and authorized gateway initialization/catalog handling | Version0.2.14 deployed; search/scrape and native product consumption verified; three authenticated session/trace pairs each contain nine spans |
| Nasiko model router | Separate `LLMService` route requiring its own endpoint, credential and reviewed prices | No paid routed generation verified; direct OpenAI and hosted model-free research are separate integrations |
| Gmail | CareerFlow's own `gmail.readonly` OAuth, bounded alert/response reads, local parsing and normalized idempotent events | Native LinkedIn alert workflow read ten messages/seven days and extracted 69 opportunities; response workflow read four of at most five messages, producing four review items and zero automatic matches; zero mutations/model calls |
| Local telemetry | Structured JSONL with workflow/activity identifiers, PID, timings and error type | No prompts, candidate content, API keys, or invented token/cost metrics are logged |
| Application effects | Preserved independent V1 sandbox portal; V2 reviewed manual application confirmation | V1 crash recovery reconciled one receipt after two submit attempts. V2 records explicit manual confirmation; fixture lifecycle events are labeled. No real ATS submissions or outbound messages |

## Diagrid: durable provider work and waiting

V2 registers `careerflow.discovery.v2`, `careerflow.opportunity.v2` and `careerflow.mailbox.v2`. Individual opportunities persist `retrieve_jd`, `research_policy`, `retrieve_evidence`, `analyze_fit`, `strategy`, `tailor_resume` and `outreach`. Separate discovery/mail activities are `discovery_search` and `process_mail`. Human approval, manual confirmation, referral waiting and follow-up remain native events/timers.

The first real Ramp opportunity completed all seven preparation stages with synthetic candidate evidence, actual OpenAI/Relate and a compiled one-page PDF. A committed research result survived PID `18688` → `13084`; a committed real fit result survived `12708` → `10992` without another paid fit. A required-referral fixture survived `6872` → `1972` in the same workflow, received its referral and ended INTERVIEWING. Two copies of one synthetic mailbox event produced one history event and cancelled follow-up. The four-scenario harness completed at `2026-12-11T22:51:30.991271Z`.

Cloud activities return only `ok`, `run_id`, `status`, `result_ref` and `error_code`; events carry opaque local references. Candidate evidence, mail, model results and documents stay local. A recovery restart must retain both the existing `durable-agent` identity and the local data directory. Only one live worker may use that identity. The explicit LOCAL runner is a simulator, separate from these live proofs.

V1 A/B/C, independent receipt reconciliation and native timer expiry are retained as historical product evidence. See [V2 recovery](evidence/careerflow-v2-live.json), [V2 cloud metadata](evidence/careerflow-v2-cloud-metadata.json), [V1 recovery](evidence/careerflow-live.json) and [V1 timers](evidence/careerflow-timers.json).

## Relate relationship memory

`GraphMemory(path, mode="relate")` uses the actual embedded engine. It models candidates, skills, experiences, projects, companies, jobs, policies, contacts, applications, resume versions and interactions. Evidence/contact/policy/application lookups traverse relationships. V2 keeps separate profile projections and performs real retrieval before model analysis. Application limit checks never depend on graph freshness. The current model packet retains all verified facts with field allowlisting/redaction; job-specific fact-subset selection is a future improvement, not a claimed capability.

Relate connections are thread-affine. One dedicated owner thread performs all reads and writes, including calls from workflow activities and HTTP handlers. Projection refreshes use a transaction. IDs and payloads are query parameters; labels and relationship types are fixed internal values. Only CareerFlow's `CFNode` projection is replaced. One application process owns a given file.

`mode="local"` explicitly selects a persistent JSON adapter with the same logical interface. It is labeled LOCAL/JSON, not Neo4j. A selected Relate initialization failure is surfaced; it does not quietly switch adapters. See [Relate's Python documentation](https://relatedb.ai/docs/guides/embed/python/).

## Job discovery and policy research

The employer adapters use public read endpoints, including the documented [Greenhouse Job Board API](https://developers.greenhouse.io/job-board.html), [Ashby posting API](https://developers.ashbyhq.com/docs/public-job-posting-api) and [Lever postings API](https://github.com/lever/postings-api). They never call application-submission endpoints. Source URL validation and canonicalization reject unsafe destinations and preserve job identity while removing tracking. Descriptions retain their full text with script/style markup removed. Initial skill extraction is a labeled heuristic; unknown requirements, dates and deadlines are not invented.

The Greenhouse adapter requests `content=true` and fetches a detail record when content is absent. Duplicate postings sharing the same board and requisition are collapsed. Candidate role words prioritize returned results before the configured limit; this discovery ordering is not the final candidate-fit score.

The recovered 30-company watchlist, bounded direct startup search, LinkedIn alerts and manual URL/full-JD input enter the V2 job store. Search/alert records remain UNVERIFIED until employer confirmation. A real manual-URL workflow returned one OPEN_VERIFIED Ramp result with both Ashby/manual provenance. Alert parsing alone does not provide a public JD: missing full descriptions block before model analysis. Full oversized requests block without silent truncation. Public discovery evidence is in [V2 discovery](evidence/careerflow-v2-discovery.json).

The reviewed live numeric source remains [Google Careers Help](https://support.google.com/googlecareers/answer/6095391). Both rule phrases must be found there before those restrictions become VERIFIED/LIVE. Source failures or changed wording produce UNKNOWN. Google's referral ordering remains unknown. V2 can perform bounded public policy research for other companies, but retrieved text/model extraction does not itself verify restrictions. Any explicit human verification retains its dated source evidence. Live and fixture policy modes remain distinct.

Offline Google policy is explicitly FIXTURE, dated December 11, 2026. Fictional employer rules and synthetic candidate histories support repeatable sandbox scenarios and are not presented as real employer policies.

Version/hash-bound uncertainty acknowledgment can permit a reviewed manual decision when only policy/history completeness is unknown. It leaves policy UNKNOWN and still enforces every known quota, cooldown, duplicate, closed/expired job, invalid-history and verified referral constraint. It is a local human decision, not model permission to bypass a rule.

## Model and retrieval routes

Use `careerflow.llm.LLMService` and `careerflow.retrieval.RetrievalClient`. The old telemetry router/gateway classes were removed, leaving no alternate paid-request path. V1 keeps its deterministic LangGraph assessment; V2's model stages are integrated and live-verified. Complete-JD fit highlights include exact source excerpts. Hard strategy decisions and verified evidence IDs are narrowed in schema and revalidated. Generated resume claims select exact evidence. Screening answers and final outreach wording are composed locally; no factual gap is filled with an invented citizenship, work-authorization or accomplishment claim.

Direct OpenAI and Nasiko use separate explicit routes and credentials. Direct OpenAI is fixed to the official endpoint. Nasiko requires its own HTTPS endpoint, credential, model and reviewed price bounds. `LLMService` reserves a conservative request ceiling in a persistent repository-wide ledger before a paid call, validates structured output and evidence, caches valid results, and blocks further paid calls when usage/outcome is uncertain. It enables no paid tools, SDK retries, or model escalation. The default operational budget is $2.50 beneath the $3 hard ceiling.

The completed core proof records **21 attempts and $0.048032 accounted usage**, including two fully accounted invalid outputs, with zero unresolved reservations. The original synthetic smoke was 469 input/107 output tokens and $0.000834; its fresh-process repeat used cache at no additional cost. The V2 increment was twenty attempts/$0.047198. The ledger is always `.local/private/llm-budget.sqlite3`, independent of run directories; never reset it for more live budget. Per-request cap is $0.05. Provider billing is authoritative, and Firecrawl credits are separate.

Reviewed direct pricing for `gpt-5.4-mini` is $0.75 input, $4.50 output and $0.075 cached input per million tokens; the ledger conservatively ignores cached discounts. These published rates are separate from measured usage. [Official model reference](https://developers.openai.com/api/docs/models/gpt-5.4-mini), [pricing](https://developers.openai.com/api/docs/pricing).

Generic retrieval `auto` selects a configured gateway before a direct Firecrawl key. A partial configuration or failed gateway call never silently falls back. V2 explicitly separates ordinary direct public research from its hosted Nasiko source. Only search/scrape are permitted; no crawl, browser interaction, email or application tool is exposed. Credential/catalog checks remain distinct from successful tool execution. Source content is untrusted data. The direct read checks used the [Firecrawl API](https://docs.firecrawl.dev/api-reference/endpoint/search).

## Gmail and private evidence boundaries

CareerFlow's exact `gmail.readonly` OAuth is independent of the Codex Gmail plugin. After earlier profile connectivity, bounded native V2 workflows read ten LinkedIn-alert messages/seven days and extracted 69 job records; a response scope of at most five messages/seven days found four, matched none automatically and queued four for review. Both used zero model calls and zero mailbox mutations. Raw mail stays local. Stable IDs prevent duplicate history entries, explicit review resolves ambiguous matches, and response cancellation is committed before workflow delivery. [Sanitized Gmail evidence](evidence/careerflow-v2-gmail.json).

The private master was ingested locally into fourteen evidence records, with original bytes preserved. No private model transmission has been authorized. Each opportunity requires approval of the exact redacted evidence/job packet and its version/hash before direct OpenAI use. Names, contact details, raw TeX, paths, source spans and mail are excluded. Nasiko and Firecrawl never receive candidate evidence. The live PDF and model proofs used the synthetic profile.

## Nasiko hosting and observability

The sanitized, model-free `careerflow-research` agent is deployed as `0.2.14` using Nasiko's [A2A contract](https://docs.nasiko.com/build/a2a). Initialized gateway discovery and actual Firecrawl search/scrape passed. Native Diagrid discovery consumed one hosted result, preserving the Nasiko session and trace IDs. Completed-request replay reused its local journal with no fresh invocation; complete saved history recovered a truncated scrape display without repeating the tool. See [integration status](INTEGRATION_STATUS.md) and [product evidence](evidence/careerflow-v2-nasiko-product.json) for the distinct hosted tool, consumption and observability checks.

Only public search/scrape are allowed; 41 other tools were blocked. The isolated package has no private resume, Gmail token or direct OpenAI credential. Its local CLI boundary uses its own authentication and a restricted environment. Gateway execution must preserve the actual authorized inbound `traceparent`; it is never fabricated. [Gateway documentation](https://docs.nasiko.com/build/mcp/agent-integration), [deployment](https://docs.nasiko.com/build/deploy), [Session Trace](https://docs.nasiko.com/dashboard/sessions-and-traces). Direct Firecrawl and direct OpenAI success are not Nasiko tool/model-routing proof.

The inspected [Ankit starter](https://github.com/nasiko-ankit/brief-graph-diagrid) informed documented protocol research. CareerFlow implementations are original; no unlicensed starter implementation was copied. See [RESEARCH.md](RESEARCH.md), [STARTER_BASELINE.md](STARTER_BASELINE.md) and [INTEGRATION_STATUS.md](INTEGRATION_STATUS.md) for attribution, configuration and current evidence.

## Integration tests

The complete V2 regression passed **311 tests in 102.69 seconds with no skips**. Core commit `99aea55d86475fd79c81e79ab29cd92e9e95030e` was published on `codex/careerflow-v2` and passed [GitHub Actions run 48893332824](https://github.com/Harshvardhan-Garude/CareerFlow/actions/runs/48893332824). Later narrow guard checks are recorded separately; this CI result belongs to that commit.

Historical checkpoints remain: 14 provider/memory tests, 78 early MVP tests, the 26-test mocked retrieval subset and the 168-test guarded-provider milestone. Mocked HTTP and the LOCAL workflow runner are not live integration proof; native Relate tests use the actual engine. [Original provider evidence](evidence/provider-live-check.json), [V2 discovery](evidence/careerflow-v2-discovery.json), [V2 recovery](evidence/careerflow-v2-live.json) and Gmail evidence remain separate records.

Run the complete suite in the CareerFlow environment:

```powershell
.\.venv\Scripts\python.exe -m pytest -q
```

The [verification report](VERIFICATION.md) records the complete project's tests and live workflow checks.
