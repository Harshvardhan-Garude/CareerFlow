# CareerFlow autonomous discovery and referral results

Measured December 11, 2026, America/Los_Angeles. This is a subsequent V3
implementation checkpoint. The recorded V2 submission and its evidence remain
preserved at [the V2 tag](https://github.com/Harshvardhan-Garude/CareerFlow/tree/careerflow-hackathon-v2-2026-12-11).
This report publishes public job information and aggregate measurements only.

CareerFlow now acquires sources inside a real Diagrid workflow, automatically
normalizes and ranks opportunities, verifies employer descriptions, and presents
a bounded shortlist. It also maintains a separate durable referral lifecycle
with reviewed drafts, explicit manual-send confirmation and restart-safe waiting.
No real application or outbound message was sent during verification.

## Autonomous acquisition and corrected ranking

The original native acquisition was
`cf-v4-discovery-af4de94f63c64a9397273be04aa1cb6a`.
It completed 65 activities in 167.798 seconds. Its 32 source units
covered all thirty existing watchlist companies, Simplify, and previously saved
alert/manual/startup candidates. The existing seventy-five local candidates were
explicitly labeled saved inputs; they were not described as newly fetched mail
or newly executed hosted research.

| Measurement | Original live acquisition |
| --- | ---: |
| Watchlist companies attempted | 30 |
| Successful bounded public source checks | 7 |
| Partial reads | 9 |
| Access/rate-limit blocked | 8 |
| Failed requests | 3 |
| Unsupported source coverage | 3 |
| Acquired candidate records entering normalization | 1,433 |
| Unique normalized candidates | 1,096 |
| Duplicates removed | 337 |
| Initial unsuitable candidates filtered | 979 |
| Initial broad candidates | 117 |
| Individual employer descriptions verified | 30 |
| Model calls for acquisition/ranking | 0 |

Feed size, candidate count and verification count describe different stages.
Some complete feeds contain more than the 200 candidates retained for a company.
Workday and SmartRecruiters queries are bounded to two pages, with incomplete
pagination reported. A complete read of a particular public board does not mean
the company's entire global recruiting inventory was exhaustively searched.

| Outcome | Companies | Observed boundary |
| --- | --- | --- |
| Complete | Airbnb, Databricks, DoorDash, Pinterest, ServiceNow, Snowflake, Stripe | Current public ATS responses read successfully; the ServiceNow engineering query returned zero records on that board, not proof that the employer has no vacancies |
| Partial | Amazon, Atlassian, Google, Intuit, LinkedIn, Meta, Oracle, Qualcomm, Walmart Global Tech | Bounded search/pagination or incomplete public retrieval; unverified hits remain unverified |
| Blocked | Adobe, Expedia, NVIDIA, Palo Alto Networks, PayPal, Snap, Visa, Workday | Access restrictions or rate limits; no circumvention or false zero-job claim |
| Failed | Capital One, Salesforce, Uber | HTTP 400 for the first two configured public interfaces; HTTP 406 for Uber |
| Unsupported | Apple, Cisco, Microsoft | No usable posting links established within the authorized bounds |

The direct Firecrawl discovery journal recorded **29 request reservations, 24
completed requests and five unresolved outcomes** for this acquisition. These
are that discovery journal's request measurements, **not overall provider totals
or independently confirmed billed credits**. Automatic repetition of unresolved
requests was withheld. Fallback
was limited to accessible careers pages without supported posting links; blocked
pages did not trigger another retrieval route. See [source implementation and
evidence boundaries](AUTONOMOUS_SOURCES.md).

Review exposed two concrete ranking problems: Canadian locations ending in `CA`
could be read as California, and generic programming overlap could overrate
hardware/robotics roles. Country-aware location classification now rejects the
foreign-only cases, retains explicit U.S. options on multi-country postings with
a review flag, and prefers structured country evidence where available.
Specialist hardware, robotics, embedded, mobile and machine-learning work requires
corresponding verified candidate evidence before entering the shortlist. Missing
specialist evidence leaves a verified job available for review.

The correction was applied through a **new native saved-evidence rerank**:
`cf-v4-discovery-fdaec1d7f61249b0afd12bd7be6ed82f`.
The original workflow history was retained. No provider request was repeated.
The corrected source-level funnel filtered 986 candidates, retained 110 broad
candidates, and selected thirty for verification review. Of those thirty, 26 had
usable saved employer proof; four lacked earlier proof and stayed unverified.
The remaining eighty broad candidates were deferred by the configured bound.
The final automatic shortlist contains ten jobs. This rerank is not a second
fresh acquisition or thirty new employer requests.

## Simplify results

The adapter discovered the repository's current `dev` branch and read the
machine-readable listings file. The live acquisition used blob revision
`ae2f77d5fa3383999c1987d8bfd7cead5a9d5f86`.

| Measurement | Live acquisition |
| --- | ---: |
| Records retrieved and normalized | 18,048 |
| Invalid records | 0 |
| Source-marked active records | 3,072 |
| Source-marked closed records | 14,976 |
| Active visible listings aged 0d, 1d or 2d | 129 |
| Fresh listings newly seen by this persistent adapter | 129 |
| Employer verification established by the repository alone | 0 |

Freshness uses Pacific calendar days. First discovery, source posting and source
update dates are distinct. Persistent blob/hash cursors and normalized caches
prevent repeated processing of an unchanged source revision. These live totals
differ from the earlier reconnaissance capture because the upstream revision
changed. Neither count was substituted for the other.

No license was found in the reviewed repository metadata/tree. The original
adapter reads public facts for local job tracking with attribution; the upstream
dataset and implementation are not redistributed. Every recommended application
still requires current employer evidence. Fresh Simplify ingestion does not imply
that every job in the final cross-source shortlist was posted within 48 hours.

## Automatically selected public opportunities

The following ten entries come from the saved final dashboard projection for
the corrected batch. They were not manually substituted into the result set.
Employer availability is an observation at verification time, not a promise that
a posting remains open later. Deterministic scores are ranking aids, not hiring
probabilities. Unknown dates and application policies remain unknown.

| Company | Public job | Review note |
| --- | --- | --- |
| Snowflake | [Software Engineer - Backend](https://jobs.ashbyhq.com/snowflake/3eb872af-0ab1-4986-8f72-e7321fcd1538) | Review current description and policy before applying |
| Pinterest | [Data Analytics Engineer II](https://www.pinterestcareers.com/jobs?gh_jid=8213988) | Employer-source reconciliation completed; preparation finished, with policy/history review still required |
| DoorDash | [Software Engineer I, Entry-Level — Fall 2026–Summer 2027 graduation](https://job-boards.greenhouse.io/doordashusa/jobs/8163709) | **Graduation eligibility requires explicit review**; inclusion does not establish eligibility |
| Snowflake | [Software Engineer - Trust & Platform Security](https://jobs.ashbyhq.com/snowflake/2887def2-f6d8-44fb-b6c4-976329de7d5f) | Review current description and policy before applying |
| DoorDash | [Software Engineer, Backend (All Teams)](https://job-boards.greenhouse.io/doordashusa/jobs/8138486) | Review current description and policy before applying |
| Snowflake | [Software Engineer (AI-Native), Database Engineering](https://jobs.ashbyhq.com/snowflake/073c91f2-0758-4544-9297-3f48a81fb04d) | Suggested resume track is an organizational aid, not proof of specialist qualification |
| DoorDash | [Software Engineer, Data Engineering](https://job-boards.greenhouse.io/doordashusa/jobs/8192116) | Review required experience in the specific data stack |
| Snowflake | [Software Engineer — Engineering Systems, Continuous Integration](https://jobs.ashbyhq.com/snowflake/588be0e2-889d-4324-a72a-48fc0b1d9594) | Review current description and policy before applying |
| Snowflake | [Software Engineer - Postgres](https://jobs.ashbyhq.com/snowflake/6e96b818-2350-4601-8bdd-7ddd6c4a5f6d) | Review current description and policy before applying |
| Snowflake | [Software Engineer - Database Engineering](https://jobs.ashbyhq.com/snowflake/db1375f0-ea5d-404a-b640-259f94dbc995) | Review current description and policy before applying |

Two additional personalized preparations were explicitly approved and completed
all seven stages each. Snowflake Backend received a fit assessment of **84/100**
and retained **seven exact verified claims**. Pinterest Data Analytics Engineer II
received **78/100** and retained **eight exact verified claims**, after its
employer-source identity was reconciled. These assessments are not calibrated
hiring probabilities.

Both tailored PDFs compiled to one page. Verification found all **15 of 15**
selected claims exactly preserved, with no observed clipping in the rendered
pages. The private documents remain local. Both strategies remain `NEEDS_REVIEW`
because company policy and application history are unresolved; completed
preparation is not permission to apply. Exact-packet consent, the shared budget
ledger and earlier private results remain preserved.

## Relationship memory and professional lookup

Three public professional contact proposals were evaluated through actual
Neo4j Relate. The observed projection contained **133 nodes and 151 edges**.
Public employment, imported connections, confirmed interactions and known
relationships are distinct. A public contact is not assumed to know the candidate.

Hunter completed three bounded professional lookups under a three-lookup cap.
The observed account credit balance changed from 50 to 47. All three results
were `ACCEPT_ALL`: one provider-found result and two provider-inferred results.
None is described as a guaranteed deliverable or individually verified mailbox.
Names and professional addresses remain local and are not published here.

The separately approved professional Gmail scopes returned zero matching
messages each. No relationship was invented from that absence. Four existing
ambiguous application observations still have zero confirmed matches. The repeat
mailbox pass produced zero new processing/imports; application history remains
incomplete. No email was sent or modified.

## New native referral recovery evidence

The synthetic lifecycle
`cf-referral-0cd9ae0714e748b5a01cfd8a30965c21`
used a real public opportunity/contact context with synthetic candidate/actions
and an explicitly accelerated **600-second** demonstration wait. The worker
changed from PID **6820** to **13084**. Before/after evidence confirms:

- The same workflow ID and the exact same pending deadline.
- All six completed stage references preserved.
- The same committed Hunter result reused; the three lookup count did not rise.
- Waiting continued after restart without another outreach confirmation.

A simulated referral response then triggered reassessment and reached
`NEEDS_REVIEW`, because the real company's policy remained unknown. Recovery did
not silently waive policy uncertainty. This is observed recovery of committed
results and durable waiting; it is not a guarantee of exactly-once external
billing or a demonstration of a 48-hour elapsed wait.

A second, explicitly synthetic lifecycle,
`cf-referral-d623769935e54afc8298e3400054609a`,
used a **10-second** referral timer. It timed out, reassessed to `READY_TO_APPLY`,
accepted a simulated application confirmation, then processed a simulated
interview response. Two copies of the response produced **one response-event
record and one processing result**. The final state was `INTERVIEWING`, with
follow-up `CANCELLED`. These are simulated events, not a real application or
interview outcome. Private normal waits remain user-selected 48 or 72 hours.

Local safe evidence snapshots are preserved in
`.local/autonomous/referral-before.json`, `referral-after-restart.json`,
`referral-after-response.json` and `referral-timeout-*.json`. Raw runtime stores,
private data and contact addresses are not added to the repository.

## Daily workspace, scheduling and validation

The existing dashboard now exposes the all-thirty-plus-Simplify sweep, truthful
source coverage, freshness, provenance, eligibility review and resume tracks.
Private referral controls show ranked contacts, unsent drafts, current state and
deadline. Draft review and manual sending are separate explicit confirmations;
opening a posting or generating a draft does not create an application/send event.
Historical applications can be recorded only through explicit user confirmation.
The public synthetic view remains separate from private contacts and mailbox data.

The complete regression passed **626 tests in 300.20 seconds** after routing,
retrieval-repair and outbox changes. Further focused checks cover final review
repairs to import projection, source identity and lifecycle updates; published CI
is the final complete-suite authority. JavaScript syntax and synthetic DOM
checks covered the four workspace views, unknown coverage counts, escaped source
text, referral confirmation guards and demo isolation. Local tests and synthetic
checks are separate from the live provider/workflow measurements above.

The persistent daily coordinator remains **disabled**, with its existing 10 AM
Pacific configuration and no budget approval. It supports a single legacy daily
cycle, not separate new 8 AM Simplify and 10 AM thirty-company cycles. Those two
manual discovery routes are available now; unattended scheduling needs a new
versioned coordinator, exact source/permission review and explicit approval.
Independent referral timers are already implemented and verified above. No
unattended OpenAI, Hunter or Firecrawl schedule was enabled, and existing ChatGPT
Career Scout/search automations were unchanged.

The final global model ledger records **43 attempts and $0.110305 lifetime
accounted usage**, with **zero outstanding or unresolved reservations**. The
increment from the previous 34-attempt/$0.085955 checkpoint is **nine attempts
and $0.024350**. The ledger and its existing $2.50 operational/$3 hard limits
remain authoritative. These OpenAI measurements are separate from Firecrawl
request accounting and Hunter credits; zero unresolved model reservations does
not erase the discovery journal's five unresolved retrieval outcomes.

Remaining work is explicit: review the completed private materials and
graduation/policy/history uncertainty, improve unsupported source adapters within
authorized access, resolve ambiguous mailbox associations manually, and separately
review recurring execution. No hiring outcome, response-rate improvement, hours
saved or measured comparison with a naive retry implementation is claimed.
