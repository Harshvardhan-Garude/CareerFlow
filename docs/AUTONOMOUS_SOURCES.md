# Autonomous public source acquisition

Reviewed December 11, 2026 (America/Los_Angeles). These adapters preserve the
existing thirty-company watchlist. Registry configuration is not a claim that
every source succeeded. The current run's persisted coverage report is the
authority for attempted, successful, partial, blocked and unsupported sources.

## Simplify structured listings

The GitHub connector identified the current default branch as `dev` in
[SimplifyJobs/New-Grad-Positions](https://github.com/SimplifyJobs/New-Grad-Positions).
The adapter discovers the default branch and structured file on each fetch,
rather than assuming `main` or parsing the rendered README table.

Reviewed structured source:
`.github/scripts/listings.json`, tree
`a6bd31a721373456830e578bc5be16ce60ab60c7`, blob
`8d1ea532d321bbe33232e5c8f017fb661ac9151f`.
The local capture contained 18,063 records, including 3,073 marked active,
and 12,421,283 bytes. These describe that capture, not the size of a later run
or the number of employer-verified opportunities.

Observed fields include `id`, `company_name`, `company_url`, `title`, `url`,
`locations`, `active`, `is_visible`, `date_posted`, `date_updated`, `category`,
`source`, `sponsorship` and `degrees`. The adapter records first discovery
separately from source posting/update dates and retains the source listing ID.
It selects active, visible records posted zero, one or two Pacific calendar
days ago. Unknown or future dates are not silently called fresh. Eligibility
flags retain source claims without assuming the candidate qualifies.

GitHub license metadata was null and the reviewed recursive tree contained no
license/copying/notice file. **No permissive license was established.** The
implementation is an original read-only adapter for local job tracking. The
upstream dataset and source code are not redistributed in this repository.
Raw captures, normalized records and persistent revision/hash cursors remain
under ignored `.local/autonomous/simplify/`. A changed repository license is
flagged for review. No legal conclusion about redistribution is asserted.

The adapter validates the Git blob hash before accepting a response. An unchanged
revision reuses the normalized cache but recalculates freshness. A failed fetch
retains the last successful cursor. Simplify records remain `UNVERIFIED` until
an employer source proves current availability and provides the full description.

## Employer sources

`EmployerSources` overlays source mappings on `V2Discovery.watchlist()` rather
than adding another company list. Public sources configured at this review:

| Interface | Companies | Source evidence |
| --- | --- | --- |
| Greenhouse public postings | Airbnb, DoorDash, Stripe, Databricks, Pinterest | Employer careers pages and public employer-branded ATS posting links; [DoorDash board](https://job-boards.greenhouse.io/doordashusa), [Databricks listings](https://www.databricks.com/company/careers/open-positions), [Stripe search](https://stripe.com/jobs/search) |
| Ashby public postings | Snowflake | [Employer-branded board](https://jobs.ashbyhq.com/snowflake) and public posting URLs |
| Workday public search/detail JSON | NVIDIA, Adobe, Salesforce, Palo Alto Networks, Visa, Capital One, Workday | Employer-specific public posting URLs and careers-page links to the corresponding tenant/site; [Visa](https://corporate.visa.com/en/careers.html), [Workday](https://www.workday.com/en-us/company/careers/overview.html) |
| SmartRecruiters public postings | ServiceNow, LinkedIn | Employer-branded public posting URLs, [ServiceNow](https://jobs.smartrecruiters.com/ServiceNow), [LinkedIn](https://jobs.smartrecruiters.com/LinkedIn3) |
| Public careers HTML, then bounded direct Firecrawl when accessible but unsupported | Remaining configured companies | Existing official careers URLs in the preserved watchlist |

These mappings must pass a current request. Landing-page reconnaissance was
attempted once for all thirty companies and saved under ignored
`.local/autonomous/source-recon/`. HTTP 200 on a careers home page does not prove
job availability or count as complete listing coverage. Some careers pages
returned 403/406 or a redirect loop; those results were retained rather than
interpreted as zero openings. A separately published public ATS is read through
its normal unauthenticated interface; restricted pages themselves are never
bypassed, solved, or retried through another route.

Each acquisition is capped at two API pages and 200 returned candidates. Workday
and SmartRecruiters search for `engineer`, at most fifty records per page, and
report incomplete pagination when the source has more records. Full-feed APIs
are read once, then deterministically ordered by engineering title, non-senior
title and posting date. The candidate cap and source total are visible. Counts
must therefore be read with the pagination and selection fields; partial search
does not claim comprehensive coverage of every technical role.

Direct Firecrawl is only eligible after an accessible public careers page has
no supported posting links. It reuses the existing persistent V3 reservation
ledger and per-company cap: one search plus at most two scrapes per window.
403, CAPTCHA, authentication and rate-limit responses do not trigger fallback.
The source report labels the actual provider and reservation delta. Public
source HTTP responses have a six-hour cache, with cache use reported explicitly.
No OpenAI requests are made by these source adapters.

## Verification and recovery

Employer verification requires current official source evidence, a matching
company/board/post identity, at least 300 characters of description, a matching
description hash and evidence no older than two days. Generic HTML alone is
insufficient. Structured employer `JobPosting` HTML additionally requires a
matching hiring organization and an unexpired explicit availability deadline.
Authenticated LinkedIn pages are not retrieved. Explicit ATS 404/410 responses,
or an absent posting in a complete current Ashby feed, can prove closure.

Each source reports source totals, retrieved/candidate/new counts, pagination,
cache use, last success/failure and a safe error code. Blocked/unsupported reads
use unknown counts rather than zero. A later page failure preserves successful
earlier-page records and reports `PARTIAL`. Provider results and first-seen
cursors are persisted independently of the worker process. The root autonomous
workflow executes these synchronous adapters in separate durable activities;
the adapters do not launch workflows or restart the worker.

Focused tests cover fresh-window filtering, revision reuse, malformed records,
legacy Greenhouse identities, preserved cursors, bounded pagination, partial
page failure, source authority, changed/stale proof, explicit closure, source
failure preserving prior success, and access restrictions excluding fallback.
