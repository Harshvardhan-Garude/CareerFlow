# Integration status

Updated December 11, 2026. CareerFlow's existing durable application workflow remains deterministic. This integration increment adds guarded provider interfaces and validates connections separately; it does **not** claim that every planned provider call is already a durable workflow activity.

## Verified now

| Integration | Evidence and current scope | Remaining boundary |
| --- | --- | --- |
| Diagrid / Dapr | CareerFlow A/B/C recovery and native referral/follow-up timer expiry previously passed; see [verification](VERIFICATION.md) | New provider-backed activity sequence is planned below |
| Neo4j Relate | Actual local embedded engine supplies candidate evidence/contact/policy relationships | Private resume ingestion is separate from the existing synthetic fixture |
| Greenhouse and Google policy source | Prior live public job-description retrieval and official policy verification passed | Broader sources require their own validation |
| Direct Firecrawl | Credential endpoint passed at `2026-12-11T21:41:12.979996Z`; one public `example.com` scrape and one one-result search passed at `2026-12-11T21:41:49.000772Z` | No private candidate data was sent; these checks do not verify Nasiko |
| Direct OpenAI | `models.retrieve` succeeded for `gpt-5.4-mini` using the direct provider credential | Real synthetic structured generation passed: 469 input + 107 output tokens; conservative estimated cost $0.000834; fresh-process cache reuse made no additional paid call |
| Nasiko MCP gateway | `RetrievalClient` implements initialized capability discovery and read-only tool calls; mocked tests pass | Gateway URL/token and an authorized inbound flow are absent; no live gateway call verified |
| Nasiko model router | `LLMService` has a separate explicitly configured route and reviewed-price requirement | Router settings are absent; no routed generation verified |
| Nasiko hosting / OTel | Public hosting/trace contract researched | No hosted CareerFlow deployment or OTel export configuration; no hosted trace claimed |
| Gmail through the connected Codex plugin | Read-only profile access succeeded | This is a different authorization context from CareerFlow's local OAuth client |
| Gmail through CareerFlow | User consent completed; private token validated with exactly `gmail.readonly`; live profile connectivity passed at `2026-12-11T21:56:21.716948Z` | Message reading/search and response processing remain untested; send/draft-write methods are not implemented |
| Private resume | TeX file moved into ignored local storage with byte-preserving verification | No model call has used the private resume; no completed tailored LaTeX output claimed |

The Firecrawl scrape returned one document with nonempty content in 594.16 ms; search returned one result in 414.76 ms. Metadata-only evidence is stored in ignored `.local/integration-checks/firecrawl-health.json` and `firecrawl-live.json`. Account balances, credentials, source content and candidate facts are not included. Provider billing remains authoritative; these timings do not establish a latency guarantee.

## Provider interfaces and credential isolation

Use `careerflow.llm.LLMService` for model suggestions and `careerflow.retrieval.RetrievalClient` for search/scrape. The earlier `telemetry.NasikoRouter` and `telemetry.NasikoReadOnlyGateway` were retired; telemetry is now metadata logging only.

`RetrievalClient` selects one route before making requests. `auto` prefers a configured Nasiko gateway and otherwise selects a configured direct Firecrawl key. A partial gateway configuration is an error. Authentication failures, permission denials, timeouts and tool errors never switch providers. Explicit `direct`, `gateway` and `disabled` modes are also available.

| Setting | Purpose |
| --- | --- |
| `CAREERFLOW_RETRIEVAL_MODE` | `auto`, `gateway`, `direct` or `disabled` |
| `FIRECRAWL_API_KEY` | Used only with the fixed official Firecrawl API endpoint |
| `MCP_GATEWAY_URL`, `MCP_GATEWAY_TOKEN` | Nasiko endpoint and its separate agent credential |
| `CAREERFLOW_MCP_SEARCH_TOOL`, `CAREERFLOW_MCP_SCRAPE_TOOL` | Optional exact advertised names when multiple permitted connectors match |
| `CAREERFLOW_RETRIEVAL_TIMEOUT_SECONDS` | Bounded request timeout |
| `CAREERFLOW_LLM_PROVIDER` | Explicit `offline`, `openai` or `nasiko` route |
| `CAREERFLOW_OPENAI_API_KEY`, `CAREERFLOW_OPENAI_MODEL` | Direct OpenAI credential and reviewed model |
| `NASIKO_ROUTER_BASE_URL`, `NASIKO_ROUTER_API_KEY`, `NASIKO_ROUTER_MODEL` | Separate Nasiko model-routing configuration |
| `NASIKO_ROUTER_PRICES_REVIEWED`, `NASIKO_ROUTER_INPUT_USD_PER_MILLION`, `NASIKO_ROUTER_OUTPUT_USD_PER_MILLION` | Explicit reviewed upper-bound router prices before paid routing |

Direct OpenAI uses only `https://api.openai.com/v1`; direct Firecrawl uses only `https://api.firecrawl.dev/v2`. Redirects are disabled. A legacy `OPENAI_API_KEY` requires explicit opt-in and an explicitly official endpoint; it is not automatically reused as a Nasiko credential.

`RetrievalClient.search()` and `.scrape()` are asynchronous and return provenance, timestamps, duration and documents marked as untrusted source content. `.status()` makes no network request. `.health_check()` checks credentials or the gateway catalog and returns metadata only. A successful health check does not claim successful tool execution. Direct checks use the [Firecrawl credit-usage endpoint](https://docs.firecrawl.dev/api-reference/endpoint/credit-usage); retrieval uses the documented [search](https://docs.firecrawl.dev/api-reference/endpoint/search) and [scrape](https://docs.firecrawl.dev/api-reference/endpoint/scrape) APIs.

## Model and development budget

The reviewed direct model is `gpt-5.4-mini`, also available through its dated snapshot `gpt-5.4-mini-2026-03-17`. On December 11, 2026, published standard rates were **$0.75 input, $4.50 output and $0.075 cached input per million tokens**. These are token rates, not a measured session charge. [OpenAI model reference](https://developers.openai.com/api/docs/models/gpt-5.4-mini), [OpenAI pricing](https://developers.openai.com/api/docs/pricing).

`LLMService` exposes schema-validated fit, strategy and materials suggestions. Candidate evidence IDs and exact resume claims are validated after generation; deterministic constraints still control eligibility, quota and approval. The service grants no model tools, does not send applications/messages, disables SDK retries and does not escalate to another model after a failure.

Every paid model request reserves a conservative upper bound in one repository-wide SQLite budget ledger before network access. The default operational limit is $2.50, below the hard $3.00 ceiling; each request is capped at $0.05. Accounting deliberately uses uncached input rates. Reported token usage settles successful requests; missing usage or uncertain outcomes retain their reservation and block further paid calls pending evidence-based billing reconciliation. Exact validated results can be reused from the persistent cache without another paid request. Resetting an application data directory does not reset the ledger.

The real structured-generation smoke passed at `2026-12-11T21:48:47.464292Z`: 469 input and 107 output tokens, conservatively estimated at **$0.000834**. A fresh process repeated the identical request at `21:49:13.415835Z` and served the cache with **$0 additional cost**. The persistent ledger contains one paid attempt, $0 outstanding reservations and $2.499166 remaining under the operational ceiling. Provider billing remains authoritative. Firecrawl credits are separate. Safe evidence: [integration checks](evidence/integration-checks.json).

## Nasiko hosting and trace requirements

Nasiko's documented container contract requires an agent card at `/.well-known/agent-card.json`, A2A `message/send`, and HTTP 200 health handling. CareerFlow's existing browser/API app alone is not evidence of that hosting contract. Nasiko supports local-image deployment with `nasiko deploy` and remote source builds with `nasiko upload`; a real deployment and invocation must be verified separately. [A2A contract](https://docs.nasiko.com/build/a2a), [deployment documentation](https://docs.nasiko.com/build/deploy).

The gateway receives its own bearer credential and the current inbound request's `traceparent`. Tool discovery can work outside a live flow; tool execution requires an authorized flow. CareerFlow initializes the gateway, fetches the current catalog, selects an exact advertised read-only search/scrape name and preserves that inbound header against HTTP auto-instrumentation. It rejects missing flow context, ungranted/ambiguous tools and approval requirements without silently using a direct key. [Gateway integration contract](https://docs.nasiko.com/build/mcp/agent-integration).

The inspected [Ankit reference project](https://github.com/nasiko-ankit/brief-graph-diagrid) uses platform-injected model/gateway settings and `OTEL_EXPORTER_OTLP_ENDPOINT`, `OTEL_SERVICE_NAME`, and `OTEL_LOGS_EXPORTER`. None of those OTel settings is currently configured here. Local timing records are not hosted trace evidence; Nasiko's [Session Trace view](https://docs.nasiko.com/dashboard/sessions-and-traces) must show an actual invoked flow before hosted observability is claimed. Provider implementations here are original; no unlicensed reference source was copied.

## Planned nine activity boundaries

These are future integration boundaries requested for the expanded agent, not nine newly deployed activities:

| Boundary | Intended persisted result and control |
| --- | --- |
| 1. Search opportunities | Dated source results through the selected read-only retrieval route |
| 2. Retrieve individual job descriptions | Full source content and stable job identity, with retrieval provenance |
| 3. Research company policies | Dated reviewed evidence; unsupported restrictions remain unknown |
| 4. Retrieve candidate evidence from Relate | Exact candidate evidence IDs and known-contact relationships |
| 5. OpenAI fit analysis | Schema-validated fit result, budget reservation and usage/cache record |
| 6. Generate strategy | Bounded suggestion subordinate to deterministic policy, history and quota checks |
| 7. Tailor LaTeX resume | Evidence-preserving output from the private master, followed by human review |
| 8. Outreach generation | Draft for a verified known contact; no implicit send |
| 9. Gmail response processing | Separately authorized read access, normalized idempotent events and follow-up cancellation |

Provider I/O belongs inside durable activities, with input hashes, reusable results and explicit blocked states for authorization, credits or unknown paid outcomes. The current workflow still registers `evaluate`, `prepare`, `waiting`, `referral_sent`, `referral_result`, `approval`, `submit`, `response` and `follow_up`; its existing deterministic behavior and sandbox portal remain unchanged by this provider work. The new provider interfaces and budget cache prepare for the future boundaries without claiming they are already wired together.

## Private local assets and Gmail boundary

The OAuth client JSON and master TeX resume were moved into `.local/private/gmail/client_secret.json` and `.local/private/resume/master.tex`. Hashes were preserved, access was restricted to the current Windows user and SYSTEM, and the original source copies were removed. Private environment paths now point to those locations. The files remain ignored by Git; their contents are not public evidence.

A configured OAuth client is not an authorized mailbox token. After the user completed Google consent, CareerFlow's separate local token passed a live `users.getProfile` request using only the `historyId` field selector at **1:56 PM Pacific on December 11, 2026**. The response body was not parsed, displayed or saved. The stored scope is exactly `https://www.googleapis.com/auth/gmail.readonly`. The token remains in ignored `.local/private/gmail/token.json`, with Windows access limited to the current user and SYSTEM. The running dashboard reports `LIVE_VERIFIED` for Gmail without a restart.

This establishes CareerFlow's own authentication independently of the connected Codex Gmail plugin. No email contents were read, searched or sent; no drafts or mailbox changes were made, and no private resume was submitted to a model. Mailbox retrieval and normalized response processing remain future work. No new OpenAI calls were made for this Gmail verification; the accounted total remains $0.000834 with zero outstanding reservations.

## Verification scope

Retrieval's focused suite passed 26 mocked tests covering provider selection, key isolation, capability discovery, gateway permission outcomes, safe errors and metadata, source validation and no-fallback behavior. The existing native Relate and earlier live durability evidence remain separate. The last complete code suite passed **168 tests in 41.73 seconds with no skips**. This includes 35 budget/model tests, 26 retrieval tests, 28 Gmail tests and two status tests, alongside the existing product tests. The subsequent Gmail verification changed reports/evidence only; the full code suite was not rerun for that documentation update. Live checks are separate; missing Nasiko credentials are not counted as a successful integration. Public metadata: [integration-checks.json](evidence/integration-checks.json).
