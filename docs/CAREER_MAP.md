# Career Map

Career Map is a local, read-only explorer for CareerFlow's stored career evidence and job-search relationships. It connects resume evidence and skills to jobs, companies, preparation records, resume versions, contacts and referral records. It reads the graph and saved records; opening, searching or refreshing the map does not start discovery, a model call, outreach or an application.

## Views

- **Private:** open `/v3?view=map`, or choose **Career Map** in the dashboard. Select a node to inspect its saved details and connected records. Search and type filters help find a job, piece of evidence or contact. Available preparation and compiled-resume links open existing results.
- **Redacted:** open `/v3?view=map&mode=redacted`. This shows the actual stored connection structure with anonymous node identifiers and generic labels. Names, resume claims, exact skill labels, job/company/contact details, private record identifiers, source URLs and document links are removed on the server. Graph counts and topology remain visible. This is a redacted view of real stored structure, not a synthetic execution.
- **Synthetic:** `/v3?view=map&mode=demo` remains separate and uses synthetic candidate records. The existing public demonstration does not gain access to private profile or relationship data.

The redacted page loads only the redacted map response, not the private dashboard. Its non-map navigation is hidden; returning to private mode requires explicit navigation. Map responses are not intended for shared caching.

## Reading the graph

A connection records a specific kind of evidence: an experience uses a skill, a job mentions that skill, a company has a job, or a referral record targets a job and involves a contact. Publicly sourced professionals are not automatically represented as people the candidate knows. Confirmed relationships remain distinct from public contact proposals.

Prepared materials and submitted applications are distinct. A preparation node or a compiled resume does not mean an application was sent. Likewise, a referral record may still contain an unsent draft. Inspect its status before interpreting the connection.

The graph reflects stored observations and can include jobs outside the current shortlist, uncertain policies and records requiring review. It does not establish that every posting is currently open or recommended. Refresh reads the saved state; fresh employer verification remains a separate workflow.

## Implementation boundaries

The map combines the evidence/preparation and referral graph views, using actual Relate reads when Relate is configured. SQLite remains authoritative for transaction states and approvals. The graph is a rebuildable projection, not a replacement for workflow history or the budget ledger.

Private node details use explicit allowlists. Credentials, raw mailbox contents, raw LaTeX and local filesystem paths are excluded even from the map's private response. Redacted responses use a stricter projection with remapped identifiers. The map has no write controls or external graph service and uses no third-party frontend assets.

Verification covers relation integrity, actual Relate export, private/redacted/synthetic boundaries and browser navigation. Live workflow states and paid provider ledgers are preserved during deployment.

## Verified local snapshot

The first combined private view returned **211 nodes and 330 relationships**, with no omitted records: one candidate, fourteen experience/project evidence items, ten skills, five preparations, five resume versions, two referral records, four contacts, twenty-five companies, 120 stored jobs and twenty-five policy records. These are graph contents, not 120 current recommendations or twenty-five verified policies. The daily shortlist remains ten jobs.

The redacted response retained the same node/edge totals, while checks against 180 private labels and evidence strings found none in its serialized response. All redacted node identifiers were remapped; private details, actions and statuses were absent. The separate synthetic view returned 33 nodes and 84 relationships.

Browser checks verified map loading, grouped overview, type filtering, keyboard node selection, zoom, saved resume links and contact details. All five private compiled PDFs have validated local links. No private names, resume facts or contact details are included in this report.
