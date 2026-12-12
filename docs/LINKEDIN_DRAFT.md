# LinkedIn post draft

**UNSENT — review before publishing.** This draft distinguishes recorded hackathon work from later V3 improvements. Refresh the linked results report before posting; no private candidate, resume or mailbox details belong in the post.

---

I built CareerFlow around a job-search problem that application bots tend to miss: deciding which role deserves the next application, whether a referral should come first, and what still needs attention after an interruption.

For Durable Agents Hack Day, I connected real Diagrid workflows, local Neo4j Relate evidence, guarded OpenAI preparation and a model-free Nasiko researcher using Firecrawl. The recorded version passed 311 tests. Recovery checks showed completed research and paid-fit results surviving worker restarts, and duplicate response events producing one history entry rather than repeated follow-ups.

After recording, I started turning that demonstration into a more useful personal workflow. The first V3 acquisition checked four public ATS sources: 1,388 raw records became 1,280 normalized records, then 72 broad candidates were manually narrowed to eight employer-verified postings. A native V3 discovery workflow processed those eight jobs through 14 completed activities.

The boundaries matter: that is not a claim that the workflow autonomously crawled 1,388 jobs. Only one company from the existing thirty-company watchlist was covered. Several dates and company policies remain unknown.

V3 retrieves a job-specific subset of verified facts through Relate and shows the exact minimized packet before creating private work. After explicit approval, three preparations completed all seven stages and produced three inspected PDFs plus six unsent drafts. Unknown policies still require review. The final V3 suite passed 470 tests; its additional model usage was $0.037923, with retrieval/service billing separate. No real applications or messages have been sent.

My main lesson: keep application rules, approvals and committed results outside the model. Durable execution becomes useful when it can prove what already happened—and stop when the next step needs a person.

[CareerFlow repository](https://github.com/Harshvardhan-Garude/CareerFlow) · [Measured results](https://github.com/Harshvardhan-Garude/CareerFlow/blob/codex/careerflow-v3/docs/PRODUCT_RESULTS.md)

---

Before publishing: confirm that the V3 branch/results link is public and refresh any changed metrics. The approved [synthetic screenshot](assets/v3-synthetic-dashboard.jpg) shows historical V2 demo records in the new V3 UI; do not describe it as a private preparation screenshot. The stable hackathon tag is `careerflow-hackathon-v2-2026-12-11`. This file is a draft, not a publication action.
