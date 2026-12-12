# Durable referral lifecycle

`careerflow.referral.v1` is a new workflow definition registered on the existing
Diagrid worker. V1/V2/V3 definitions and histories remain in place. Its cloud
input contains only an opaque `run_id`; event signals carry an opaque
`event_ref`. Contacts, addresses, drafts, professional correspondence and Hunter
results stay in the ignored local data directory.

## Behavior

Six independently cached activities prepare existing research, graph-ranked
contacts, a committed or explicitly requested Hunter result, deterministic
strategy, references to existing application materials and source-backed local
drafts. No language-model call occurs in this referral workflow. Preparing new
personalized application materials still uses the existing preparation and
exact-packet consent workflow.

Reviewing a draft and confirming actual manual sending are distinct actions.
Only confirmed sending starts the persisted 48-hour or 72-hour referral wait.
Messages are never sent by this module. Accelerated timers require an explicitly
synthetic profile and remain labeled simulated.

A confirmed referral response or an expired timer causes an availability and
eligibility reassessment. Current company limits, history, duplicate prevention,
required referrals and scoped uncertainty acknowledgment remain deterministic.
Unknown policy does not become unrestricted because a response arrived. A
declined or absent required referral keeps the application on hold.

The default employer check uses the free public ATS adapter directly, with at
most two attempts for explicitly retryable failures. It never falls back to paid
Firecrawl retrieval. The application can inject its other free employer
verifier. Provider failures pause for review while retaining completed results.
Existing provider ledgers govern any explicitly requested Hunter call; an
uncertain paid outcome is not automatically retried here.

Manual application confirmation for a private profile uses the existing V2
approval/material-version/current-policy checks. That confirmation starts a
persisted follow-up timer. A matched response or closure cancels the pending
follow-up action. Cancellation is logical: an already scheduled backend timer
may still expire, but cannot create a follow-up after cancellation.

## Relationship evidence

`ReferralMemory` performs real Relate queries for Contact → Company → Job and
candidate relationship paths. SQLite remains authoritative for records and
state changes.

- `KNOWS` requires explicit confirmed relationship evidence.
- An imported LinkedIn connection becomes `CONNECTED_TO`, not `KNOWS`.
- Publicly researched professionals remain public contacts.
- Observed Gmail messages demonstrate message existence; a matching identity
  does not establish a personal relationship or willingness to refer.
- Shared university or former-employer paths require separately verified facts
  on both candidate and professional records.
- Current-employer evidence must be dated and no older than 90 days for ranking.
  Hunter applies its stricter freshness gate when a lookup is requested.

The explainable score is an outreach priority, not a referral probability.
Prior outreach to the same person about an equivalent opportunity blocks a
duplicate confirmation. No shared background is inferred from a name.

## Persistence and recovery

INTERVIEWING completes the referral orchestration, while later explicitly confirmed OFFER, REJECTED or CLOSED outcomes can still update the local application tracker. Those updates use the persistent event journal and duplicate protection; they do not restart the completed cloud workflow, repeat preparation or arm a new timer. The UI requires an explicit final-outcome choice and surfaces invalid confirmations.

`referrals/referrals.sqlite3` stores lifecycle records, immutable stage results,
activity attempts/PIDs, event identities, the event delivery outbox and unique
outreach keys. A stable input event ID is processed once at the application
level. Reusing it for different content or a different event type is rejected.

The native orchestrator retains its pending event waiter when a timer wins the
race, so the next human update is not consumed by an abandoned waiter. It
performs no network calls and computes no wall-clock time. Timer deadlines are
committed by activities before the orchestrator receives them.

Received referrals and application responses for linked private preparations
enter the existing V2 normalized event/outbox flow with stable identities.
Declines are stored explicitly because the legacy generic referral event means
received. Closures cancel linked pending follow-ups. Synthetic lifecycle events
never update private preparations. The application must periodically flush both
the referral and V2 outboxes after the shared worker starts.

## Safe synthetic verification interface

The gated demo route can use `create_referral_demo` with either case:

1. `public_committed_hunter`: an existing public job and source-backed private
   contact with an attached committed Hunter artifact. The helper copies those
   public facts and the committed reference to a synthetic partition. It makes
   no Hunter call. Public evidence must exclude the contact and address.
2. `fixture_lifecycle`: a separate synthetic employer/job/contact/policy for
   testing timeout, manual-application confirmation and response cancellation.

After `engine.start(run)`, wait for `AWAITING_OUTREACH_REVIEW` and submit:

```python
engine.event(run_id, "draft_reviewed", {
    "id": "stable-review-id", "confirmed": True,
    "version": current["version"], "draft_hash": current["draft_hash"]})
engine.event(run_id, "outreach_sent", {
    "id": "stable-sending-id", "confirmed": True,
    "channel": "EMAIL", "simulated": True})
```

Restart only the owned worker while waiting. Compare the same workflow ID,
deadline, stage references and provider ledger before/after. A public job with
unknown policy should resume to `NEEDS_REVIEW`, not be forced to application
readiness.

For the separate fixture, allow the accelerated timer to expire. When it reaches
`READY_TO_APPLY`, use `application_confirmed` with `confirmed: true` and
`simulated: true`. Then send the same `response` event twice, using the same
stable `id`, `confirmed: true` and `outcome: "INTERVIEWING"`. Exactly one event
should be processed, and follow-up status should be `CANCELLED`.

## Automated checks and limits

Run the isolated tests without accessing live services or private state:

```powershell
.venv\Scripts\python.exe -X utf8 -m pytest tests/test_referrals.py -q
```

The tests use temporary databases, synthetic facts and mocked external
providers. They cover separate sending confirmation, persistent deadlines and
Hunter reuse, event deduplication, stale-timer protection, current policy/history
guards, closure, privacy envelopes, real local Relate queries, linked V2
response semantics and bounded free retrieval. Local restart tests are not
evidence of a Diagrid restart; record the separate native verification result.

Gmail-to-referral association is not automatic in this increment. The lifecycle
accepts normalized, explicitly confirmed matched outcomes. Uncertain mailbox
associations remain in the review queue. Changed contact/candidate/job facts
invalidate a previous draft review; prepare and review a fresh lifecycle when
the existing draft no longer matches its scope.

No guarantee is made that an external provider performs or bills an operation
exactly once. The tested guarantee concerns committed local results, event
application and preventing another lookup after a result has been committed.
