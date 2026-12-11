# CareerFlow V2 implementation and evidence

Updated December 11, 2026. V1 remains available at `/`; the live V2 workspace is at `/v2`. This report separates completed live verification from work still being verified.

## Milestone A: live opportunity to reviewed materials

A real Ramp Machine Learning Engineer posting was discovered through the public Ashby board and processed using the synthetic candidate. Diagrid workflow `cf-v2-c3a90c9b8d4d42eb9e6a629dc095f83d` completed seven provider activity stages: full job retrieval, policy research, actual embedded Relate evidence retrieval, direct OpenAI fit, strategy, resume generation and outreach planning. The derived LaTeX compiled to a one-page PDF with Tectonic's untrusted mode. The local dashboard's result screen and synthetic PDF were inspected.

The materials are complete; the application workflow waits for policy review. Its company policy remains UNKNOWN, and the recommendation is NEEDS_REVIEW. No live application or message was sent. The completed outreach plan contained no addressed drafts because no verified contact for this company was supplied.

The initial 900-token fit request reached its output cap. Its full $0.005562 estimated usage was settled as INVALID, and the workflow blocked instead of retrying. After tightening the V2 output instructions and explicitly increasing the bounded output cap to 1,200, the same workflow resumed. Completed job, policy and Relate activities reused their original artifact references. The corrected fit response used 423 output tokens.

At this milestone the existing global ledger held six total attempts, $0.016157 accounted spending and zero unresolved reservations. This includes the earlier $0.000834 smoke test and the invalid first V2 fit. The operational ceiling remains $2.50 and hard authorization remains $3. No alternate paid ledger was created.

## Discovery and Gmail

The exact 30-company watchlist was recovered from the supplied starter list and existing Career Tracker. The five additional companies are Stripe, Databricks, Snowflake, Workday and Qualcomm. Historical sheet timestamps are not represented as new retrieval verification. The referenced startup history JSON was not found in the authorized locations and was not fabricated.

The live adapters retrieved three full, open-verified descriptions from each of Airbnb/Greenhouse, Anthropic/Greenhouse, Ramp/Ashby and Palantir/Lever. Anthropic, Ramp and Palantir are additional demonstration companies, not invented recovered watchlist entries. A search result or Gmail alert stays unverified until employer-source confirmation.

Independent native startup discovery completed with three direct Firecrawl results, correctly UNVERIFIED. Manual URL import retrieved the existing Ramp posting through Ashby, OPEN_VERIFIED, and merged manual provenance without duplicating the job. Their workflow IDs and outcomes are in [additional discovery evidence](evidence/careerflow-v2-additional-discovery.json). These checks added no OpenAI spending.

Two native V2 mailbox-related workflows completed:

| Purpose | Workflow | Observation |
| --- | --- | --- |
| LinkedIn alert discovery | `cf-v2-9c32784d7ad542e8a363efcd4c9b97f3` | Bounded to ten relevant messages from seven days; 69 extracted opportunity records |
| Application responses | `cf-v2-2ca00c95a8ef4e74a9517ea48329d78f` | Four relevant messages, zero automatic matches, four review items, zero mailbox mutations and zero model calls |

Raw Gmail content and normalized private review records remain in protected ignored local storage. No email subject, sender, message body, token or candidate contact details are included in this report.

## Private resume and consent

The unchanged master TeX source was ingested locally into fourteen source evidence records: one education entry, three employment headings and two project headings. Its original byte hash remains checked before tailoring. Private output is excluded from Git. The private profile is not authorized for external model transmission.

The dashboard provides a per-opportunity preview of the exact minimized evidence packet. Authorization binds its hash, candidate version and public job version. Names, contact details, TeX source, file paths and mailbox contents are excluded from the model packet. Nasiko and Firecrawl never receive candidate evidence.

Resume tailoring conservatively selects exact verified claims; it does not invent or freely rewrite achievements. Derived files preserve the master design. Two pdfTeX-only Unicode directives are conditionally guarded for Tectonic/XeTeX compatibility, while the master remains unchanged. Compilation uses fixed arguments, no shell escape and a restricted child environment; failed compilation retains source and a private error log.

## Completed V2 durability proof

The automated real Diagrid proof finished December 11 at 2:51:30 PM Pacific. Its successful research and paid-output results survived worker termination and were reused under the same workflow identities.

| Scenario | Workflow | Observed result |
| --- | --- | --- |
| Interrupted research | `cf-v2-6a41872333254d76b8f455bd078416d2` | PID 18688 to 13084; original research artifact reused; preparation finished after a separately corrected strategy validation issue |
| Interrupted AI | `cf-v2-7e66e82cb7ce4222ad9d75a62129344f` | PID 12708 to 10992; committed real fit result reused; exactly one paid fit request for this scenario |
| Referral waiting restart | `cf-v2-c3682dec52db431cb1689fec8064ba74` | PID 6872 to 1972; same synthetic workflow resumed, then completed after the normalized interview response |
| Duplicate mailbox event | Same synthetic lifecycle | Two identical normalized events produced one history event; follow-up CANCELLED |

Public opportunities have completed preparation and remain RUNNING at human review. The synthetic referral/mail lifecycle is COMPLETED. Its application confirmation is explicitly a sandbox event; no real application or message was sent. A verified synthetic referral prerequisite is enforced independently of the model's heuristic advice.

Final core-proof spending is **$0.048032 total**, 21 accounted attempts and zero outstanding reservations. V2 itself added $0.047198 across 20 attempts, including two accounted validation failures. Successful completed model calls were not repeated on recovery. The first invalid fit and later invalid strategy were blocked and accounted; revised requests were made only after explicit implementation fixes.

The complete regression run passed **311 tests in 102.69 seconds, no skips**. Later focused privacy checks cover tracking-query stripping and non-spoofable source verification. Existing V1 cloud recovery evidence remains unchanged. Diagrid independently confirms the V2 activity histories and completed synthetic lifecycle; its connector withholds payloads under the organization's metadata-only sharing setting, and the histories are unsigned. No signing or inspection of withheld payload content is claimed.

## Hosted Nasiko integration

The isolated model-free `careerflow-research` version `0.2.14` is deployed. Authentication, initialized gateway discovery, actual Firecrawl search and scrape, and native product consumption passed. Only search/scrape are permitted; 41 other Firecrawl tools are blocked. The explicit seven-file archive contains no private assets, model credentials or runtime state.

Native discovery `cf-v2-9e4e946e6018435c8f46400568858823` completed and consumed one Nasiko result. It retains session `ses_036b0a44c0db4d799dbc712d3c51d4ee` and trace `39d9be2dac2048139414cdf9b469e566` provenance. The opportunity remains UNVERIFIED until employer confirmation. Diagrid independently confirmed the completed search activity in 2.609 seconds. Re-reading the completed client request reused its persisted result with zero new CLI calls. See [product evidence](evidence/careerflow-v2-nasiko-product.json) and [cloud metadata](evidence/careerflow-v2-nasiko-cloud.json).

The CLI adapter preallocates and journals its exact session before execution, reads its full saved artifact, and blocks unknown outcomes. Lookup-only reconciliation recovered the completed scrape without repeating it. This is client replay protection, not a guarantee of exactly-once gateway billing. Direct OpenAI and independent direct Firecrawl remain separate. Independent hosted trace inspection is recorded in the final integration report. Numerical remaining hosting quota is not exposed by the verified CLI result; successful deployment demonstrates capacity for this agent. No dashboard permission has been required.
