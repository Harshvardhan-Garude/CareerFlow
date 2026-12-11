# Integrations and execution modes

CareerFlow uses explicit providers. Selecting a live provider does not silently fall back to fixture results. Transactional application state, approval versions, slot reservations and submission history belong to SQLite; relationship memory is a rebuildable projection.

| Integration | Implementation | Verified scope |
| --- | --- | --- |
| Diagrid / Dapr | Real workflow runtime, activities, durable timers and external events; see the workflow and recovery report | Original LangGraph quickstart baseline and crash recovery were verified; CareerFlow-specific evidence is recorded separately in the final verification report |
| LangGraph | Deterministic candidate/job assessment graph inside workflow activities | Explainable heuristic scoring; it is not a hiring probability and does not claim an LLM call |
| Neo4j Relate | Embedded `relate-db==1.5.0`, persisted file, graph traversal for candidate evidence, known contacts, company policies and applications | Actual engine tests passed for persistence across reopen, relationship queries, concurrent callers and refreshed projections |
| Greenhouse | Read-only public Job Board API, full job descriptions and stable company/requisition identities | Live read verified on December 11, 2026: five Anthropic job descriptions retrieved, each 7,347–12,136 characters |
| Official company policy | Cached source verification, dated evidence and conservative parsing | Google's official source verified live at `2026-12-11T20:41:03.718321+00:00`: three applications per rolling 30 days, same-job reapplication wait of 90 days |
| Nasiko-compatible model router | Optional HTTPS OpenAI-compatible chat endpoint, explicit configuration, measured call duration and returned token usage | Adapter tested with mocked HTTP; hosted Nasiko deployment and tracing have **not** been verified |
| Nasiko MCP gateway | Optional standard MCP Streamable HTTP client; only granted `firecrawl_search` / `firecrawl_scrape` tools permitted | Implemented configuration path; not live-verified, because credentials/tool grants are unavailable |
| Local telemetry | Structured JSONL with workflow/activity identifiers, PID, timings and error type | No prompts, candidate content, API keys, or invented token/cost metrics are logged |
| Sandbox submission | Separate local persistent portal and idempotency receipts | Not a real ATS submission; see the final recovery verification for tested behavior |

## Relate relationship memory

`GraphMemory(path, mode="relate")` uses the actual embedded engine. It models candidates, skills, experiences, projects, companies, jobs, policies, contacts, applications, resume versions and interactions. Candidate evidence and contact lookups traverse relationships rather than reading a decorative graph export. Application limit checks never depend on the graph projection's freshness.

Relate connections are thread-affine. One dedicated owner thread performs all reads and writes, including calls from workflow activities and HTTP handlers. Projection refreshes use a transaction. IDs and payloads are query parameters; labels and relationship types are fixed internal values. Only CareerFlow's `CFNode` projection is replaced. One application process owns a given file.

`mode="local"` explicitly selects a persistent JSON adapter with the same logical interface. It is labeled LOCAL/JSON, not Neo4j. A selected Relate initialization failure is surfaced; it does not quietly switch adapters. See [Relate's Python documentation](https://relatedb.ai/docs/guides/embed/python/).

## Job discovery and policy research

Greenhouse requests only public GET endpoints documented in the [Job Board API](https://developers.greenhouse.io/job-board.html). It never calls the application-submission endpoint. Board tokens are restricted to simple identifiers, and arbitrary URLs are rejected. Descriptions are reduced to plain text with scripts/styles removed. Required/preferred skill extraction is a limited, labeled heuristic; unclassified requirements, dates and deadlines remain unknown.

The provider requests `content=true` and fetches a detail record when content is absent. Duplicate postings sharing the same board and requisition are collapsed. Candidate role words prioritize returned results before the configured limit; this discovery ordering is not the final candidate-fit score.

Policy research currently has one reviewed live source: [Google Careers Help](https://support.google.com/googlecareers/answer/6095391). Both rule phrases must be found on that specific source before numeric restrictions become VERIFIED/LIVE. Source failures or changed wording produce UNKNOWN, with no assumed unlimited applications. Referral ordering remains unknown. Other companies remain UNKNOWN unless supplied with explicit fixture policy evidence or a separately implemented reviewed source. Live and fixture caches are separate and expire after 24 hours.

Offline Google policy is explicitly FIXTURE, dated December 11, 2026. Fictional employer rules and synthetic candidate histories support repeatable sandbox scenarios and are not presented as real employer policies.

## Optional Nasiko connection

Configure server-side values only:

```text
OPENAI_BASE_URL=<Nasiko router HTTPS base URL including /v1 if required>
OPENAI_API_KEY=<injected router credential>
OPENAI_MODEL=<configured model>
MCP_GATEWAY_URL=<Nasiko Streamable HTTP MCP endpoint>
MCP_GATEWAY_TOKEN=<granted agent credential>
```

`NasikoRouter.complete` is an optional explanation helper. These adapter classes are not invoked by the current dashboard's normal assessment path: that path uses local deterministic LangGraph scoring, and live discovery uses Greenhouse directly. Wiring configured Nasiko calls into that path and verifying hosted traces remain follow-up work. Its output must never override deterministic eligibility, approval or submission guards. Unknown token fields remain null. `NasikoReadOnlyGateway.call` negotiates MCP using the SDK, lists granted tools, and permits only Firecrawl search/scrape. No workspace-write, email, application, or arbitrary tool calls are allowed through this adapter. Missing settings produce an explicit unavailable error.

These are new adapters against public SDK/protocol interfaces, not copied starter implementation. The preferred starter's environment conventions informed compatibility. Original starter source had no detected repository license; see `RESEARCH.md` and `STARTER_BASELINE.md` for attribution and baseline evidence.

## Integration tests

The provider/memory subset completed **14 tests passed**, using the already-installed reference environment during implementation. The provider tests use mocked HTTP and must not be counted as live integration tests. Relate tests use the real local native engine. The separate live read-only smoke result is kept in ignored `.local/provider-live-check.json`; it includes source URLs, verification timestamp, counts and content lengths, without candidate data or credentials.

Run this subset in the CareerFlow environment:

```powershell
.\.venv\Scripts\python.exe -m pytest tests/test_providers.py tests/test_memory.py -q
```

The final verification report records the complete project's tests and any additional live workflow checks.
