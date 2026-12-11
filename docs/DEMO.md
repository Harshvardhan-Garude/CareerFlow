# CareerFlow demonstrations

## V2: live preparation and manual application tracking

Open `/v2` on the running loopback server. Use the **synthetic verification** profile for a public demonstration. Do not show private profile, mailbox or compiler-log contents. The V1 sandbox remains available at `/` and has a separate walkthrough below.

The recorded V2 verification completed **all four recovery checks at 2:51:30 PM Pacific on December 11, 2026**. Its baseline first completed preparation at 2:33 PM: workflow `cf-v2-c3a90c9b8d4d42eb9e6a629dc095f83d` retrieved a public job, researched its policy status, retrieved Relate evidence and completed live OpenAI fit, strategy, resume-material and outreach stages. That public opportunity remains NEEDS_REVIEW because the company policy is unknown. Preparation is complete; no real application was submitted.

### A short product walkthrough

1. Show discovery provenance and the full job description. Distinguish a confirmed public ATS opening from an unverified search result or a pasted local description.
2. Show fit reasoning and evidence IDs. Identify the model provider and explain that the score is a ranking heuristic, not a hiring probability.
3. Show policy evidence and the strategy. Unknown restrictions remain unknown. A prepared draft does not override a review gate.
4. Show the tailored resume source and output status, the change summary and copy-only outreach drafts. Show a PDF only when its actual compilation status is COMPILED.
5. Show activity references and PID changes. The baseline's blocked model call did not discard completed research: the restarted process reused the same JD, policy and Relate references.
6. Explain the next human actions: review/approve the current version, submit manually on the employer's site, then explicitly mark the application as applied. Opening a link is not a submission. Read-only Gmail events can update tracking and cancel follow-ups; CareerFlow sends no messages.

The completed report records **$0.048032 total accounted development usage across 21 paid attempts**, including the earlier $0.000834 provider smoke. V2 added **$0.047198 across 20 attempts**, including two fully accounted invalid outputs. There are **zero unresolved reservations**. Cached recovery is not another paid request. Provider billing remains authoritative; Firecrawl credits are separate. See [VERIFICATION.md](VERIFICATION.md) for independently inspected cloud evidence and later totals.

### Reproduce the baseline, then continue recovery

Only one owned worker may use the existing `durable-agent` identity in Diagrid project `default`. Stop the project's competing live worker before starting the harness. Keep the existing global budget ledger and connection configuration; do not reset either to retry a failed demo.

```powershell
# New bounded live run: public jobs, synthetic candidate, existing guarded ledger.
.\.venv\Scripts\python.exe scripts/live_v2_demo.py `
  --data-dir .local/live-v2/new-run `
  --output .local/live-v2/new-run/verification.json `
  --max-output-tokens 1200 `
  --baseline-only

# After reviewing/correcting any blocker, continue that exact run and evidence.
.\.venv\Scripts\python.exe scripts/live_v2_demo.py `
  --data-dir .local/live-v2/new-run `
  --output .local/live-v2/new-run/verification.json `
  --max-output-tokens 1200 `
  --resume
```

The harness owns port 8011 by default. It preserves the data directory, workflow IDs, attempt evidence and worker-generation numbering across `--resume`. `--baseline-only` records materials completion without claiming recovery scenarios passed. With `--keep-running`, the final worker remains for inspection; stop that owned worker before invoking the harness again. An unresolved paid outcome blocks further model calls and needs evidence-based reconciliation, not an automatic retry.

### Four V2 recovery proofs

The safe report at `.local/live-v2/milestone-a/verification.json` now has `completed: true` and all four scenarios marked `passed`:

| Scenario | Observed evidence |
| --- | --- |
| Interrupted research | Workflow `cf-v2-6a41872333254d76b8f455bd078416d2`; PID `18688` → `13084`, then corrected-input completion on `12708`. The same committed policy result was reused twice; the completed JD reference survived. |
| Interrupted AI assessment | Workflow `cf-v2-7e66e82cb7ce4222ad9d75a62129344f`; PID `12708` → `10992`. The real fit result was committed before the exit and reused on attempt 2. JD retrieval executed once. |
| Referral waiting | Fixture workflow `cf-v2-c3682dec52db431cb1689fec8064ba74`; PID `6872` → `1972` during the native wait. Its synthetic referral response continued the same workflow through approval/manual confirmation. |
| Duplicate mailbox event | Two copies of one synthetic message produced exactly one history event on that referral workflow. The native lifecycle completed with INTERVIEWING and follow-up CANCELLED. |

The research and AI scenarios finish preparation while their opportunity workflows remain RUNNING for human review. The report marks the **harness** complete; it does not claim every public opportunity completed its lifecycle. The referral scenario alone reaches native COMPLETED using clearly labeled fixture/manual events. Its required-referral policy was corrected explicitly and reevaluated under the same run before the wait demonstration; completed unchanged research was retained.

The checkpoint fault is armed only in explicit demo/crash mode and fires after a committed stage result. It does not intentionally interrupt an in-flight paid model request. The referral and mailbox scenarios use fixture/synthetic lifecycle events, not a real referral, email or application. Public research and actual model calls are separately labeled.

Use the safe JSON report for IDs, PIDs, completed references, attempt counts, cache reuse and costs. Do not publish `.env`, runtime databases, private artifacts, raw messages or worker logs. The earlier V1 recovery evidence remains separate and valid.

## V1: preserved three-minute sandbox demonstration

## Preparation

Use synthetic data only. For an interactive offline walkthrough, run `scripts/Start.ps1 -Local -Demo` and open `http://127.0.0.1:8010`. Its banner must say LOCAL simulator; do not use it as proof of cloud durability.

For the real recovery demonstration, configure the private `.env` with the existing Diagrid connection. Stop any other worker you own that uses the same identity. Run:

```powershell
.\.venv\Scripts\python.exe scripts/live_demo.py --keep-running
```

The script owns port 8011, creates fresh synthetic application records, runs A/B/C, and leaves its last worker available at `http://127.0.0.1:8011`. The console prints the private evidence location. It never stops an unrelated process. Each new run gets new application/workflow IDs; restarting within a scenario keeps its existing ID.

Keep the dashboard, terminal, and Diagrid run view ready. The verified reference execution took approximately 44 seconds for the complete automated run; network timing will vary. Use the stored evidence if a live network interruption prevents a new run, and say that you are showing a recorded verification.

## 0:00–0:25 — The problem and candidate

“Application bots optimize for volume. CareerFlow optimizes for the next best move. It knows which job fits, whether the candidate can apply, and whether a referral should come first. Pending work survives a worker crash.”

Show the synthetic Alex Demo profile and evidence IDs. Open a generated resume to show that each claim comes from candidate evidence. Point out the SANDBOX banner: no actual application or message is being sent.

## 0:25–1:00 — A: Spend the last slot wisely

Open the Google demo roles. The candidate has two submissions in a three-application rolling window. Backend Software Engineer is the strongest match; Applied ML and Senior Platform remain held.

Show the policy source, used/remaining slots, missing qualifications and strategy explanation. Explain that this is a dated policy fixture applied to fictional openings; the official Google source is separately refreshable.

“The LLM cannot override this limit. Approval, current policy and slot reservation are checked transactionally immediately before submission.”

Show the winner’s receipt and the automated result: three workflows started concurrently, repeated actions, exactly one new sandbox submission.

## 1:00–1:40 — B: A referral survives restart

Open Relay Labs. Its known synthetic contact produces REFERRAL_FIRST and a draft request. The user confirms sending; CareerFlow does not send the message. The agent then waits on a persisted Dapr timer or a referral event.

In the run evidence, show the same workflow ID before and after the worker PID changes. Show `assessment_executions: 1`: completed reasoning did not run again. A simulated referral event releases the wait; approval remains a separate human decision.

“The wait lives in Diagrid, so the worker does not have to remain alive for 48 hours. Our demonstration accelerates that wait.”

## 1:40–2:25 — C: Crash after acceptance

Show the Seedling AI application’s timeline. The candidate approved a specific version. The independent sandbox portal accepted it, and the worker exited before recording completion.

Show the new PID, `submit` attempt 2, and `receipt_reconciled`. The portal contains one receipt under the same idempotency key.

“Durability retries work. Idempotency prevents repeated side effects. CareerFlow uses both.”

No second start request is used to recover either interrupted workflow. The replacement worker reconnects to the same identity and resumes pending work.

## 2:25–2:50 — D/E: Strategy and tracking

Seedling AI has a known hiring contact but no employee referral path, so it uses APPLY_FIRST and prepares post-application outreach. Show the simulated interview response and `followup_status: CANCELLED`.

“A response becomes part of application history immediately and cancels an unnecessary follow-up, including the race where its timer is just firing.”

## 2:50–3:00 — Scope and close

“This V1 demonstration uses real Diagrid durability and embedded Relate with synthetic jobs and candidates. Its portal and recruiter events are explicitly sandboxed. The V2 product connects live providers separately; consult the integration report for current hosted Nasiko evidence.”

Leave the workflow timeline and single receipt visible.

## Evidence checklist

Use `docs/VERIFICATION.md` to verify the reference IDs and counts. A successful replay of the automated script must show:

- A: one new submission, two older fixture submissions, maximum three.
- B: same workflow ID, different PID, one assessment execution.
- C: same workflow ID, two submit activity attempts, one portal receipt, `reconciled: true`.
- Recruiter response: INTERVIEWING and follow-up CANCELLED.

The earlier generic `crash-mxjfb7lcllew` / `crash-mxjfb7lcz6tn` quickstart runs are historical setup proof. Present the `cf-…` CareerFlow runs as the product demonstration.
