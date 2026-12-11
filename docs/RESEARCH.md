# Source and integration research

Checked on December 11, 2026. These findings distinguish permission to inspect or run a public example from permission to redistribute its implementation. No starter source was copied into CareerFlow by this research task.

## Event requirements

The [organizer builder guide](https://hackersquad.io/events/durable-agents-hack-day-agents-that-wont-quit/resources) names all three requested starters. It directs builders to run an original example first, then prove recovery of the **same workflow instance** after completed work. It recommends a baseline and interrupted run, a stable sandbox request key for external actions, and evidence of completed versus retried steps.

The [rules](https://hackersquad.io/events/durable-agents-hack-day-agents-that-wont-quit/resources?tab=rules) require Diagrid durability; Relate and Nasiko are optional for the event, although requested for CareerFlow. They require attribution and applicable-license compliance. Listing a repository does not provide an explicit source license. A pre-existing project basis requires organizer clearance; CareerFlow is a new isolated project rather than a modification of the existing Intent application.

The [submission guide](https://hackersquad.io/events/durable-agents-hack-day-agents-that-wont-quit/resources?tab=submission) lists December 11, 2026, **4:30 PM America/Los_Angeles** as the deadline and 5:30 PM PST for live demos. Include a public repository, video, reproducible recovery commands, the instance ID, and disclosure of simulated services. The form's pre-existing-code field records starter reuse.

## Source reuse audit

Public GitHub repository metadata and recursive trees were checked, including license, copying and notice filenames. A missing license is recorded as unresolved, not permissive.

| Source | Reviewed commit | License finding | CareerFlow treatment |
| --- | --- | --- | --- |
| [Preferred Nasiko/LangGraph starter](https://github.com/nasiko-ankit/brief-graph-diagrid) | `5cbd9d32c5e452bab3ed7c1c05465a4e8a672e78` | GitHub license metadata is null; no license file found | Inspect/run unmodified for evaluation; do not redistribute or adapt source until permission is established |
| [Alternative durable starter](https://github.com/jpadams/durable-agents-starter-repo) | `14220fbd90b08ed37239bfdca7ed150d69db510e` | GitHub license metadata is null; no license file found | Same restriction |
| [CrewAI research demo](https://github.com/diagrid-labs/crewai-research-demo) | `92809d950b18f60841ad3c0ced370481d72ca52a` | GitHub license metadata is null; no license file found | Reference only; no second agent framework introduced |
| [Career Ops](https://github.com/career-ops-hq/career-ops) | `d240e69333739ccbd77ec30ba601063c911801f6` | Root code is MIT, copyright 2026 Santiago Fernández de Valderrama | Product inspiration only unless a specific copied component is separately listed |
| [Official Diagrid quickstarts](https://github.com/diagridio/catalyst-quickstarts) | `78696d1e2389b32f7ff55646aef5aea1e7fe7ef7` | GitHub license metadata is null; no root license found | Follow official documented APIs with new implementation; do not assert source-copy permission |

Career Ops' employer-registry data has a separate [CC BY 4.0 license](https://github.com/career-ops-hq/career-ops/blob/main/employers/LICENSE) and third-party notices. Its [MIT code license](https://github.com/career-ops-hq/career-ops/blob/main/LICENSE) requires preservation of copyright and permission notices when substantial source is copied. No registry dataset was reused here.

## Sponsor setup and boundaries

- **Diagrid/Dapr:** The [official Python workflow quickstart](https://docs.diagrid.io/getting-started/quickstarts/workflow/?language=python) needs a Diagrid account, CLI, Python 3.12+, and uv; its workflow demonstration can run without an LLM key. The [LangGraph durable-agent guide](https://docs.diagrid.io/getting-started/quickstarts/ai-agents/) documents `diagrid.agent.langgraph.DaprWorkflowGraphRunner`. Catalyst connections need the project HTTP and gRPC endpoints plus an App ID API token. Use a dedicated identity, and preserve it across worker restarts.
- **SDK license:** The `diagrid` package is under a modified Business Source License 1.1. Its published license grants non-production use. Production use has additional conditions; this sandbox demo does not establish production-use permission. See [package metadata and license](https://pypi.org/project/diagrid/).
- **Nasiko:** The preferred starter's [setup guide](https://github.com/nasiko-ankit/brief-graph-diagrid#run-it-on-nasiko) documents platform-injected `OPENAI_BASE_URL`, `OPENAI_API_KEY`, `OPENAI_MODEL`, `MCP_GATEWAY_URL`, `MCP_GATEWAY_TOKEN`, `NASIKO_STATE_URL`, `NASIKO_AGENT_TOKEN`, and OpenTelemetry settings. Deployment, router configuration, Firecrawl connector permission, and sessions/traces require an authorized Nasiko account. A local adapter or local logs must not be presented as a hosted Nasiko deployment or verified dashboard trace.
- **Relate:** [Relate by Neo4j](https://neo4j.com/labs/genai-ecosystem/relate/) is an embedded graph database, not an Aura database connection. It is Apache-2.0. Install `relate-db`, then `import relate` and `relate.connect('./careerflow.rl')`; no account is required. The [Python guide](https://relatedb.ai/docs/guides/embed/python/) documents in-memory, directory, and `.rl` file stores. Use a single writer for a file store. [Windows x86-64 wheels](https://pypi.org/project/relate-db/) are published.
- **Firecrawl:** Live discovery needs either authorized `firecrawl_search`/`firecrawl_scrape` tools through the Nasiko gateway or a configured direct API integration. Missing access must produce an explicit unavailable state, never a fixture falsely labeled live.

The preferred starter pins `diagrid[langgraph]==0.5.4` and `relate-db==1.5.0`. Its OpenTelemetry SDK/API/exporter range is `>=1.39.1,<1.40`, with `opentelemetry-util-genai>=0.4b0,<1`; comments explain compatibility issues outside those ranges. Original tests require pytest, pytest-asyncio and respx. These are upstream requirements, not a claim that tests or cloud recovery have run.

## Confirmed company policy

[Google Careers Help: Apply for a job](https://support.google.com/googlecareers/answer/6095391), checked December 11, 2026, confirms a maximum of three applications in a rolling 30-day interval and a 90-day delay before applying to the same job again. It recommends added experience for later technical-role applications, but that recommendation is not an additional hard eligibility rule.

Store the source URL and checked date alongside those numeric rules. Use complete candidate history to compute eligibility; unknown history cannot establish an unused slot. Application status changes should not erase prior submission dates. UTC timestamps and explicit boundary tests are implementation decisions because the help page does not specify timestamp granularity or timezone. Referral priority is not established by this source and must remain unknown or an explicitly labeled heuristic.
