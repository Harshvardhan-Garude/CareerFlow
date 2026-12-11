# Integrations and execution modes

CareerFlow uses explicit providers. Selecting a live provider does not silently fall back to fixture results. Transactional application state, approval versions, slot reservations and submission history belong to SQLite; relationship memory is a rebuildable projection.

| Integration | Implementation | Verified scope |
| --- | --- | --- |
| Diagrid / Dapr | Real workflow runtime, activities, durable timers and external events | CareerFlow A/B/C verified against the cloud control plane; same-instance crash recovery, single-receipt reconciliation and native referral/follow-up timer expiry passed |
| LangGraph | Deterministic candidate/job assessment graph inside workflow activities | Explainable heuristic scoring; it is not a hiring probability and does not claim an LLM call |
| Neo4j Relate | Embedded `relate-db==1.5.0`, persisted file, graph traversal for candidate evidence, known contacts, company policies and applications | Actual engine tests passed for persistence across reopen, relationship queries, concurrent callers and refreshed projections |
| Greenhouse | Read-only public Job Board API, full job descriptions and stable company/requisition identities | Live read verified on December 11, 2026: five Anthropic job descriptions retrieved, each 7,347–12,136 characters |
| Official company policy | Cached source verification, dated evidence and conservative parsing | Google's official source verified live at `2026-12-11T20:41:03.718321+00:00`: three applications per rolling 30 days, same-job reapplication wait of 90 days |
| Direct OpenAI | `LLMService`: explicit official endpoint, structured suggestions, evidence validation and persistent paid-request budget | Real synthetic structured generation verified: 469 input / 107 output tokens, estimated $0.000834; fresh-process cache reuse added no cost. Separate from the deterministic product flow |
| Direct Firecrawl | `RetrievalClient`: read-only search/scrape using a separate direct key and official v2 API | Live credential check, one public `example.com` scrape and one one-result search passed; no candidate content used |
| Nasiko model router | Separate `LLMService` route requiring explicit endpoint, credential and reviewed upper-bound prices | Settings absent; no routed generation, hosted deployment or hosted trace verified |
| Nasiko MCP gateway | `RetrievalClient`: initialized JSON-RPC catalog discovery, exact granted read-only tool names and inbound flow authorization | Mocked behavior verified; URL/token and authorized flow absent, so no live gateway call verified |
| Gmail | Connected Codex plugin and CareerFlow's own local OAuth verified independently | Local token has exactly `gmail.readonly`; live profile request succeeded at `2026-12-11T21:56:21.716948Z`. Email reading/search remain untested; no sending/draft methods exist |
| Local telemetry | Structured JSONL with workflow/activity identifiers, PID, timings and error type | No prompts, candidate content, API keys, or invented token/cost metrics are logged |
| Sandbox submission | Separate local persistent portal and idempotency receipts | Crash after portal acceptance recovered with two submit activity attempts and exactly one receipt; no real ATS submission |

## Relate relationship memory

`GraphMemory(path, mode="relate")` uses the actual embedded engine. It models candidates, skills, experiences, projects, companies, jobs, policies, contacts, applications, resume versions and interactions. Candidate evidence and contact lookups traverse relationships rather than reading a decorative graph export. Application limit checks never depend on the graph projection's freshness.

Relate connections are thread-affine. One dedicated owner thread performs all reads and writes, including calls from workflow activities and HTTP handlers. Projection refreshes use a transaction. IDs and payloads are query parameters; labels and relationship types are fixed internal values. Only CareerFlow's `CFNode` projection is replaced. One application process owns a given file.

`mode="local"` explicitly selects a persistent JSON adapter with the same logical interface. It is labeled LOCAL/JSON, not Neo4j. A selected Relate initialization failure is surfaced; it does not quietly switch adapters. See [Relate's Python documentation](https://relatedb.ai/docs/guides/embed/python/).

## Job discovery and policy research

Greenhouse requests only public GET endpoints documented in the [Job Board API](https://developers.greenhouse.io/job-board.html). It never calls the application-submission endpoint. Board tokens are restricted to simple identifiers, and arbitrary URLs are rejected. Descriptions are reduced to plain text with scripts/styles removed. Required/preferred skill extraction is a limited, labeled heuristic; unclassified requirements, dates and deadlines remain unknown.

The provider requests `content=true` and fetches a detail record when content is absent. Duplicate postings sharing the same board and requisition are collapsed. Candidate role words prioritize returned results before the configured limit; this discovery ordering is not the final candidate-fit score.

Policy research currently has one reviewed live source: [Google Careers Help](https://support.google.com/googlecareers/answer/6095391). Both rule phrases must be found on that specific source before numeric restrictions become VERIFIED/LIVE. Source failures or changed wording produce UNKNOWN, with no assumed unlimited applications. Referral ordering remains unknown. Other companies remain UNKNOWN unless supplied with explicit fixture policy evidence or a separately implemented reviewed source. Live and fixture caches are separate and expire after 24 hours.

Offline Google policy is explicitly FIXTURE, dated December 11, 2026. Fictional employer rules and synthetic candidate histories support repeatable sandbox scenarios and are not presented as real employer policies.

## Model and retrieval routes

Use `careerflow.llm.LLMService` and `careerflow.retrieval.RetrievalClient`. The old telemetry router/gateway classes were removed; telemetry no longer provides an alternate paid-request path. The normal application workflow still uses deterministic LangGraph assessment. Provider validation does not mean the planned model-backed activity sequence is integrated.

Direct OpenAI and Nasiko use separate explicit routes and credentials. Direct OpenAI is fixed to the official endpoint. Nasiko requires its own HTTPS endpoint, credential, model and reviewed price bounds. `LLMService` reserves a conservative request ceiling in a persistent repository-wide ledger before a paid call, validates structured output and evidence, caches valid results, and blocks further paid calls when usage/outcome is uncertain. It enables no paid tools, SDK retries, or model escalation. The default operational budget is $2.50 beneath the $3 hard ceiling.

Reviewed direct pricing for `gpt-5.4-mini` is $0.75 input, $4.50 output and $0.075 cached input per million tokens; the ledger conservatively ignores cached discounts. These published rates are separate from measured usage. [Official model reference](https://developers.openai.com/api/docs/models/gpt-5.4-mini), [pricing](https://developers.openai.com/api/docs/pricing).

Retrieval `auto` selects a configured gateway before a direct Firecrawl key. A partial configuration or failed gateway call never silently falls back. Only search and scrape are permitted; no crawl, browser interaction, email or application tool is exposed. Health checks return metadata and distinguish credential/catalog success from tool execution. Search/page content remains untrusted input. The direct read checks used the [Firecrawl API](https://docs.firecrawl.dev/api-reference/endpoint/search).

## Nasiko hosting and observability

Nasiko's [A2A contract](https://docs.nasiko.com/build/a2a) calls for an agent card, `message/send` and health handling; [deployment](https://docs.nasiko.com/build/deploy) can build locally or upload source. This project has not been deployed to Nasiko. Gateway execution requires both the agent credential and the current authorized inbound `traceparent`; discovery alone does not establish execution. The adapter initializes, fetches a fresh catalog, uses the exact permitted tool name and preserves the flow header. [Gateway documentation](https://docs.nasiko.com/build/mcp/agent-integration).

The inspected [Ankit starter](https://github.com/nasiko-ankit/brief-graph-diagrid) uses injected model/gateway and OTel settings. Those hosted settings are absent here. JSONL timings and local budget metadata are useful development evidence, but are not proof of a Nasiko [Session Trace](https://docs.nasiko.com/dashboard/sessions-and-traces). No routed cost or hosted trace is invented.

These implementations use documented SDK/protocol contracts. No unlicensed starter implementation was copied. See [RESEARCH.md](RESEARCH.md), [STARTER_BASELINE.md](STARTER_BASELINE.md) and the current [integration status](INTEGRATION_STATUS.md) for attribution, configuration, private-data handling and the future nine activity boundaries.

## Integration tests

The original provider/memory subset completed **14 tests passed**; the earlier MVP suite completed **78 passed with no skips**. Those are historical counts before this provider/budget increment, not a final count for the new work. The new retrieval suite passed **26 mocked tests**. Mocked HTTP checks are not counted as live provider calls; Relate tests use the actual embedded engine. The [original live read-only evidence](evidence/provider-live-check.json) and newer direct Firecrawl metadata are separate verification records.

Run this subset in the CareerFlow environment:

```powershell
.\.venv\Scripts\python.exe -m pytest tests/test_providers.py tests/test_memory.py tests/test_retrieval.py -q
```

The [verification report](VERIFICATION.md) records the complete project's tests and live workflow checks.
