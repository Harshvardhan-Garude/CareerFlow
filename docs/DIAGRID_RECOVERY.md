# Verified automatic recovery

Observed December 11, 2026, approximately 12:25 PM Pacific.

The baseline is recorded in `DIAGRID_BASELINE.md`. The second run used exactly one POST to the running sample:

```json
{"id":"crash-mxjfb7lcz6tn","topic":"company gala on March 15","kill_after_seconds":5}
```

The worker (PID `5216`) completed `check_venues`, then killed itself five seconds into `compare_options`. We did not stop it. The request connection failed as expected. Diagrid retained the same workflow as running, with activity 1 completed and activity 2 scheduled.

At the user's instruction, we restarted the same `crash_test:app` with the same ignored `.env`, existing `durable-agent` identity, and port 8001. The replacement worker PID was `2128` (launcher PID `23956`). **No second POST, new workflow, resume API, or external event was sent.**

The restart log starts with `compare_options`, then shows `confirm_booking` complete. It has no `check_venues` execution. Diagrid confirms the original instance `crash-mxjfb7lcz6tn` is **completed**, with all three activities completed. Overall elapsed time was **67,301 ms**, including the interruption and restart; this is not the CPU time of the graph.

- Start: `2026-12-11T20:24:35.099639157Z`
- Finish: `2026-12-11T20:25:42.399674164Z`
- Organization: `puma-poggle-the-lesser`
- Project: `default`
- App identity: `durable-agent`
- Registered graph name: `schedule-planner`
- Workflow name: `dapr.langgraph.SchedulePlanner.workflow`
- [Console run](https://catalyst.diagrid.io/workflows/durable-agent/crash-mxjfb7lcz6tn?org=f92dbaa2-9474-4a87-9157-478b6278d4bd&project=default)

Evidence: `evidence/diagrid-crashed.json`, `evidence/diagrid-recovered.json`, and ignored quickstart `baseline-worker.*.log` / `recovery-worker.*.log`. These records contain metadata, not credentials. Cloud input/output is withheld by the organization's metadata-sharing setting, and history is unsigned. Local logs corroborate the node execution order.

This proves the official sample's real Diagrid/LangGraph activity recovery. The graph's venue data and booking output are fixtures. It does not yet prove CareerFlow referral timers, approvals or submission idempotency, because those features are not implemented.

The recovered worker was left running on `127.0.0.1:8001`. Check before starting another worker; do not run competing graphs under the same identity.
