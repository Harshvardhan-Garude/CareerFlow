# Bounded professional contact discovery

CareerFlow uses Hunter directly for targeted professional email discovery. Public employer evidence and role relevance are required before a lookup. A discovered professional is not treated as a personal relationship, and Hunter results do not establish willingness to refer. Gmail remains read-only; no sending, campaign, purchase or additional verification endpoint exists in this provider.

The implementation follows [Hunter's official v2 documentation](https://hunter.io/api-documentation/v2). Authentication uses an API-key header. Account information is a free request. The account's shared credit balance is authoritative; its search and verification figures are alternative views of that pool, not additional allowances. Finder verification is retained without spending on a second verifier call.

## Recorded live verification

On December 11, 2026 Pacific, the existing Free account authenticated successfully. Its shared allocation was 50 credits, resetting January 12, 2027. Three authorized, relevant public professional lookups each reported one credit in the provider response headers. The subsequent account check independently showed three used and 47 remaining credits.

All three results were `ACCEPT_ALL`, with one `found` and two `inferred` provenance labels. These categories are preserved; delivery is not guaranteed. Names, addresses and full results remain in private local artifacts and are excluded from public evidence. No message was sent.

The initial three-attempt global allowance is now consumed. Restarting the provider and requesting a completed result returned the same result ID from cache, with a transport that forbids network requests. Network calls were zero, attempts remained three, and outstanding or unknown reservations remained zero.

## Persistence and request limits

`careerflow/hunter.py` stores its ledger and completed cache at `.local/private/hunter/hunter.sqlite3`. All API and worker instances must use this same directory. The persisted initial allowance cannot be increased by recreating a client. Each retry is an attempt. Requests reserve capacity transactionally before transmission and enforce a bounded interval; a concurrent in-flight request prevents another lookup.

A fresh account snapshot is required before a new request. Actual credit headers settle reservations. Unknown timeouts, missing credit accounting and interrupted reservations block further new lookups pending reconciliation or human review. They are never blindly retried. The only automatic finder retry is one explicitly zero-charge rate-limit rejection with a short retry delay. Completed cached results remain readable without current credentials.

Results use a stable normalized name/domain input hash. Hunter's provenance, confidence, verification category, sources and observed credit cost remain attached to the private result. Email addresses outside the verified employer domain are rejected. No address is fabricated locally.

## Relationship imports and source evidence

The approved Gmail scope was Ramp and Palantir, the preceding 90 days, at most five messages per company, with professional application, recruiting and referral criteria. The two bounded searches returned zero messages. No message bodies were fetched in these checks. This does not establish complete mailbox history and did not expand the existing read-only authorization.

`careerflow/relationship_imports.py` persists approved scopes and local receipts at `.local/private/relationships/relationship-imports.sqlite3`. Company/domain restrictions and fixed professional subject filters are enforced before and after retrieval. Message existence alone does not establish an application, referral or confirmed personal relationship.

The optional official LinkedIn connections CSV importer is implemented and tested with synthetic exports. It preserves minimal professional fields, source hashes and import dates, ignores email columns, and makes no LinkedIn requests. No real export was supplied for this verification. A first-degree connection is not assumed to be a close relationship or willing referrer.

Two new public research operations ran through the hosted `careerflow-research` agent and Nasiko's Firecrawl MCP integration. Independent authenticated session and trace reads verified both pairs:

| Public operation | Session | Trace | Spans |
| --- | --- | --- | ---: |
| Employer leadership page scrape | `ses_11c325613e294c6caf9ab18858b9db3a` | `a380d293da054f3fa865b01729c255de` | 12 |
| Employer engineering-source search | `ses_301e7eac79624b92a04854c7f6b8938a` | `61a6cbe59c0249a29e3140047bec7706` | 9 |

Two additional public employer pages were retrieved through direct Firecrawl. These four retrieval operations are separate from Hunter's three credits. Nasiko reported zero model tokens and model cost because the researcher invokes no model; Firecrawl credit charges were not exposed by the existing retrieval adapter and are not asserted to be zero. No private resume, mailbox content or professional email address was sent to the hosted researcher.

Local verification artifacts are under `.local/autonomous/hunter/`, `.local/autonomous/relationships/` and `.local/autonomous/public-contacts/`. These directories are excluded from version control. Automated tests cover quota accounting, restart reuse, concurrency, unknown outcomes, bounded retry, strict professional inputs and local relationship-import boundaries.
