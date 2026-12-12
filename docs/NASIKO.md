# Isolated hosted public research

`careerflow-research` is an original, model-free A2A agent. Its deployment archive contains exactly seven allowlisted public source/configuration files. It includes the shared `RetrievalClient`, but no candidate records, resumes, Gmail data, SQLite databases, `.env` files, direct Firecrawl keys, or OpenAI code/credentials.

The local `NasikoResearchClient` invokes the authenticated Nasiko CLI. The CLI child receives only OS paths, its own home/config locations, and proxy/certificate settings; it does not inherit CareerFlow provider credentials. Durable requests first use the documented `create-session --agent careerflow-research` command and journal that session ID before sending the public input. The adapter reads that exact session's complete saved history because CLI display output can truncate larger artifacts. It never repeats a tool execution to recover missing output. A timeout or authentication failure produces an explicit error, with no direct-provider fallback.

The hosted service discovers tools through initialized `tools/list` and allows only the advertised Firecrawl search and scrape tools. Agent-level permissions also allow those two tools and block the other 41 tools observed in the connected catalog. The application allowlist remains restrictive if the catalog changes. Search is limited to three results. Scrape rejects local/private IP destinations and removes unknown URL query parameters, retaining only bounded job identifiers and language settings. Remote page content is untrusted data.

The agent forwards the current inbound `traceparent` unchanged to each MCP request. It creates a research span with optional public workflow/activity IDs. Model usage is zero because no model is invoked. The platform's injected private HTTP MCP service is permitted only by an explicit hosted-only setting for narrow internal service names and the one exact private gateway IP observed in this deployment; local gateway configuration remains HTTPS-only. Adjacent IPs, loopback, metadata-service addresses, arbitrary hosts and public HTTP endpoints are rejected. The rejected broad single-label HTTP rule was removed and never deployed.

## Deploy and verify

Run from the repository root with an authenticated Nasiko CLI:

```powershell
python deploy/nasiko_research/build_package.py --output .local/nasiko/careerflow-research-0.2.14.zip
nasiko validate deploy/nasiko_research
nasiko upload .local/nasiko/careerflow-research-0.2.14.zip --name careerflow-research --version 0.2.14 --port 8000
nasiko auth status
nasiko status --json
nasiko mcp connections --json
```

Never upload the repository tree. Grant only the user's connected Firecrawl connector to this agent. Inspect `nasiko mcp agent-tools tools careerflow-research <connector-id> --json` and set explicit per-tool rules before executing research. Avoid a wildcard block plus exact allows: the gateway's deny precedence blocks the allowed tools too.

In this deployment, redeploying reset the connector's `enabled` flag while preserving the tool rules. Check `nasiko mcp agent-tools connectors careerflow-research --json` after every upload, then restore the authorized grant with `nasiko mcp agent-tools enable careerflow-research <connector-id>`. If a response still reports the earlier runtime version, stop/start only this idle agent to activate the latest registry image. The CLI's upload success alone is not proof that the running artifact changed.

The current gateway uses search-mode discovery: its initial catalog can contain only metadata tools. CareerFlow invokes the advertised `nasiko_search_tools` once for an exact Firecrawl operation, then accepts only the existing search/scrape allowlist and validates the returned schema. It supplies a fixed, nonpersonal objective when the connected Firecrawl schema requires one. It never invokes file, connection-management or arbitrary execution tools from the catalog.

The Python interface is:

```python
from careerflow.nasiko_research import NasikoResearchClient

client = NasikoResearchClient()
metadata = await client.health_check()
result = await client.search("site:example.com Example Domain", limit=1,
                             workflow_id="cf-v2-public", activity_id="discovery_search")
page = await client.scrape("https://example.com", workflow_id="cf-v2-public",
                           activity_id="retrieve_public_page")
```

`V2Discovery(..., hosted_research=client).nasiko(...)` normalizes the public result into a local job with Nasiko session/trace provenance. A search result remains `UNVERIFIED` until the employer's current posting is checked. This source is explicitly selected; scheduled direct Firecrawl and direct OpenAI retain their separate configuration.

Requests with both a workflow and activity ID use a persistent local SQLite journal keyed by those IDs and the public request hash. Intent and the preallocated session ID are committed before research invocation; completed results are reused after a worker restart. A timeout or crash before result commit leaves an unresolved barrier, so workflow replay cannot start another hosted chat. `await client.reconcile(request_key)` reads only a previously recorded session; absent session IDs remain unresolved. A proven failure to launch the CLI creates no uncertainty barrier. Other failures conservatively stay blocked until lookup/review. This protects CareerFlow replay, not arbitrary direct callers or gateway-side exactly-once billing.

Verification evidence is metadata-only in `.local/integration-checks/nasiko-live.json`. Deployment, initialized capabilities, actual search, actual scrape, sessions, traces, and durable discovery are independent flags. A successful deployment proves capacity for this agent; it does not establish a numerical remaining quota. Check the latest evidence and integration report before claiming any capability was verified live.

Version `0.2.14` returned one public search result and one scraped public document on December 11, 2026. The saved scrape artifact was recovered by reading its existing session after CLI display truncation, with no repeated scrape. A separate native Diagrid discovery run consumed one hosted result into CareerFlow as `UNVERIFIED`; see [product evidence](evidence/careerflow-v2-nasiko-product.json) and [Diagrid control-plane evidence](evidence/careerflow-v2-nasiko-cloud.json). Neither search visibility nor a scraped page establishes that a job is open.

## Lookup-only recovery

List unresolved request metadata locally, without displaying stored public queries or document bodies:

```powershell
@'
import json, sqlite3
with sqlite3.connect("file:.local/nasiko/requests.sqlite3?mode=ro", uri=True) as db:
    for key, state, session, error in db.execute("SELECT id,state,session_id,error FROM requests WHERE state <> 'COMPLETE'"):
        print(json.dumps({"request_key": key, "state": state, "session_id": session, "error_code": error}))
'@ | python -
```

Use a recorded request key to inspect its exact saved session and commit a recovered result. This command cannot create a session or execute a search/scrape:

```powershell
@'
import asyncio, json
from careerflow.nasiko_research import NasikoResearchClient
key = "paste-the-recorded-64-character-request-key"
result = asyncio.run(NasikoResearchClient().reconcile(key))
print(json.dumps({"provider": result["provider"], "session_id": result.get("nasiko", {}).get("session_id"),
                  "document_count": len(result.get("documents", [])), "cache_hit": result.get("cache_hit", False)}))
'@ | python -
```

If no session was recorded, or the session itself contains only a failure, recovery stays blocked. Do not erase the journal or repeatedly resume to bypass that uncertainty. Independent direct callers and gateway-side billing are outside this client's replay guarantee.

Independent authenticated `nasiko observe session <id> --json` and `nasiko observe trace-detail <id> --json` reads verified all three search, scrape and product session/trace pairs. Each trace contains nine spans and matches its session. Recorded token/cost counters are zero because this agent is model-free; this does not mean Firecrawl credits are free. No dashboard permission or manual action is required. See [observability evidence](evidence/careerflow-v2-nasiko-observability.json) and [hosted verification](evidence/careerflow-v2-nasiko.json).

## Protocol references

- [Nasiko A2A contract](https://docs.nasiko.com/build/a2a): agent card, JSON-RPC, streamed artifacts and health endpoint.
- [Nasiko MCP integration](https://docs.nasiko.com/build/mcp/agent-integration): per-agent credential, initialized discovery, current inbound flow header and failure behavior.
- [Nasiko public repository](https://github.com/Nasiko-Labs/nasiko): documented private `server` gateway service and CLI lifecycle.

The implementation was written for CareerFlow against public SDK/protocol documentation. No unlicensed starter application source was copied.


## V3 public research evidence — December 11, 2026 Pacific

The existing `careerflow-research` 0.2.14 deployment supplied new public startup search, Ramp hiring-policy search and Ramp careers scraping. Authenticated session and trace reads verified the three session/trace pairs in the local `.local/v3/research/nasiko-observability.json` capture. Startup research had 12 spans; the policy search and careers scrape had nine each. The startup results were aggregator leads and were excluded from the verified employer shortlist.

The product's public company research import consumed careers-scrape session `ses_e3d268b445c04a4d88cde49722d7cea9`, trace `a3133355d527461a8be36bb6f38e6076`. It retained public source provenance alongside two companies, two professional contact proposals and one general hiring-process claim. This is separate from the direct employer ATS capture used by the eight-job shortlist. Unverified quota and referral requirements remain unknown. Candidate facts and mailbox contents were not sent to Nasiko. The researcher made zero model calls; retrieval credit use is separate.

## Post-submission referral research — December 11, 2026 Pacific

The existing `careerflow-research` 0.2.14 deployment supplied two additional public employer research operations for the referral increment. Authenticated `nasiko observe session` and `nasiko observe trace-detail` reads independently verified the session identities, trace identities, session-to-trace references and span counts:

| Public operation | Session | Trace | Spans |
| --- | --- | --- | ---: |
| Employer leadership page scrape | `ses_11c325613e294c6caf9ab18858b9db3a` | `a380d293da054f3fa865b01729c255de` | 12 |
| Employer engineering-source search | `ses_301e7eac79624b92a04854c7f6b8938a` | `61a6cbe59c0249a29e3140047bec7706` | 9 |

Both operations reported zero model tokens and model cost. Firecrawl retrieval charges are separate and were not exposed by this adapter. Two additional employer pages were retrieved directly through Firecrawl, with that route explicitly labeled. Direct OpenAI remains a separate reasoning provider; none of this verifies the optional Nasiko LLM router.

CareerFlow consumed three public professional proposals from the captured source evidence into its private referral service and actual Neo4j Relate projection. The consumption check reported 133 nodes and 151 relationships in the projection, and zero new network calls during import. Contact records retain the relevant public evidence and hosted provenance where supplied. Public employment evidence supports a potential professional introduction; it does not create a personal relationship, assume hiring authority or promise a referral. Hunter's subsequent three targeted results remain private and are not sent back to Nasiko.

Local captures are in `.local/autonomous/public-contacts/`, including `observability-aggregates.json`; product consumption is recorded in `.local/autonomous/contacts-consumed-private.json`. Names, professional addresses and private relationship details are omitted from public evidence. No candidate evidence, private resume, mailbox content or local database was uploaded. No deployment or gateway permission change was needed for these operations.

This research consumption is verified independently of the new referral workflow's restart demonstration. At this documentation checkpoint, fresh native referral recovery and the final regression were still pending. The earlier V2 and V3 research and durability records remain historical evidence with their original scope.
