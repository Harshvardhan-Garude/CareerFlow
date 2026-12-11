# Project: CareerFlow — A Durable, Strategic Job Search Agent

We are participating in the Durable Agents Hack Day. We have limited development time and want a functional, demonstrable MVP that uses the sponsor technologies meaningfully.

## Resources

Read these first:

- Official hackathon guide: https://hackersquad.io/events/durable-agents-hack-day-agents-that-wont-quit/resources
- Preferred starter: https://github.com/nasiko-ankit/brief-graph-diagrid
- Alternative starter: https://github.com/jpadams/durable-agents-starter-repo
- https://github.com/diagrid-labs/crewai-research-demo
- Job application functionality inspiration: https://github.com/career-ops-hq/career-ops

Use the organizer-provided starter wherever permitted. Check licenses, preserve attribution and document reused versus newly implemented functionality. If reuse is not permitted, start from the official Diagrid quickstart.

## Product vision

Build a persistent AI career agent that manages a candidate's job search from discovery through applications, referrals, outreach and follow-ups.

Unlike ordinary job application bots, it researches company-specific policies and decides the appropriate strategy before applying.

## Core features

1. **Candidate profile**
   - Master resume, experience, projects, skills and job preferences.
   - Support structured profile ingestion and editable resume text.
   - Never fabricate qualifications or accomplishments.

2. **Job discovery and matching**
   - Search for real openings using Firecrawl or authorized public job sources.
   - Read full job descriptions.
   - Rank jobs by candidate fit, explaining matches and missing qualifications.
   - Deduplicate jobs using company and requisition identifiers.

3. **Company policy research**
   - Research official hiring FAQs, application limits, cooling-off periods, referral rules and deadlines.
   - Store policy evidence, source URLs, verification dates and confidence.
   - Distinguish confirmed policies from heuristics and unknown information.
   - For example, Google currently permits three applications per rolling 30-day window.

4. **Strategy agent**
   - Decide among APPLY_FIRST, REFERRAL_FIRST, HOLD and SKIP.
   - Check previous applications and known contacts.
   - Enforce verified application limits using deterministic Python logic.
   - If application history is incomplete, flag eligibility as unknown.
   - Consider job deadlines and referral availability.
   - Support configurable referral waiting periods, initially 48 hours.
   - Explain each decision.

5. **Resume and outreach**
   - Tailor resume content to the JD using verified candidate experience.
   - Generate personalized referral requests, recruiter messages and follow-ups.
   - Use verified or user-provided contacts; never invent contact information.

6. **Application lifecycle**
   - Track discovered, shortlisted, awaiting referral, awaiting approval, applied, interviewing, rejected and offer states.
   - Maintain application history, message history and next actions.
   - Accept manually supplied or simulated recruiter responses.
   - Cancel pending follow-ups when a relevant response arrives.

## Sponsor integrations

- **Diagrid Catalyst/Dapr:** Mandatory. Implement real durable workflow activities, checkpointing, retries, persisted timers and approval/resumption where supported.
- **Nasiko:** Reuse the starter's model routing, MCP gateway, agent deployment and execution tracing.
- **Neo4j Relate:** Store relationships between candidates, experiences, skills, companies, jobs, policies, contacts and applications.
- **LangGraph:** Retain the existing agent framework from the preferred starter. Do not introduce a second framework unnecessarily.

Separate agent reasoning from deterministic policy enforcement and external side effects.

## UI

Build a simple dashboard using the fastest compatible stack:

- Ranked job opportunities.
- Company policy and supporting sources.
- Recommended application strategy and reasoning.
- Tailored resume and outreach drafts.
- Application status and next actions.
- Approval controls.
- Workflow progress and recovery history.

Prioritize functionality over design complexity.

## Durability demonstration

Create three reproducible demo scenarios:

1. A candidate has already used two of three application slots at a company. The agent must rank remaining opportunities and recommend the best use of the remaining slot.
2. A candidate requests a referral and enters a durable waiting state. Restart the worker and demonstrate that the workflow resumes from the same instance.
3. The worker crashes after a sandbox application submission but before recording completion. Reconcile using a stable idempotency key or submission receipt and prevent duplicate submissions.

Use an accelerated configurable timer for the demo. Include a baseline run and an interrupted run. Record completed activities, retries, workflow IDs, process IDs and model/tool calls.

Real application submission and message sending must require explicit user approval and authorized integrations. Use a clearly labeled sandbox for today's demo. Never bypass website restrictions.

## Implementation priorities

P0: Run the original starter successfully, verify Diagrid recovery, implement job discovery, matching, policy research, strategy selection, application state and a working recovery demo.

P1: Resume tailoring, outreach drafts, Relate memory, Nasiko traces, durable follow-ups and dashboard.

P2: Real ATS integrations, Gmail integration and automated application status synchronization.

## Execution instructions

- Inspect the current workspace and available environment first.
- Examine the preferred starter and run its original tests before modifying it.
- Identify configuration requirements and give me a concise list of missing credentials or accounts.
- Create an implementation plan and immediately begin implementation using available resources.
- Do not block development on missing credentials. Provide labeled fixture-based development modes where necessary, but never present simulated integrations as real.
- Add `.env.example`, `.gitignore`, setup instructions, dependency management and tests.
- Use synthetic candidate data in public demo materials.
- Test policy limits, rolling date windows, duplicate submissions, referral timeout behavior and workflow recovery.
- Keep the project modular and avoid unnecessary complexity.
- Work toward an end-to-end demonstrable MVP before adding optional features.
- Report actual working functionality, remaining blockers, test results and exact commands to run the project.

Start now.