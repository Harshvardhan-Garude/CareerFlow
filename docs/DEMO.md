# Three-minute demonstration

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

“Diagrid durability and embedded Relate are real. Job and candidate fixtures make the demo reproducible, while Greenhouse and official policy research can read live sources. Nasiko-compatible adapters are prepared but not connected to a hosted deployment. Today’s portal and recruiter events are explicitly sandboxed.”

Leave the workflow timeline and single receipt visible.

## Evidence checklist

Use `docs/VERIFICATION.md` to verify the reference IDs and counts. A successful replay of the automated script must show:

- A: one new submission, two older fixture submissions, maximum three.
- B: same workflow ID, different PID, one assessment execution.
- C: same workflow ID, two submit activity attempts, one portal receipt, `reconciled: true`.
- Recruiter response: INTERVIEWING and follow-up CANCELLED.

The earlier generic `crash-mxjfb7lcllew` / `crash-mxjfb7lcz6tn` quickstart runs are historical setup proof. Present the `cf-…` CareerFlow runs as the product demonstration.
