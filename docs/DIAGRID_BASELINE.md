# Diagrid guided quickstart baseline

Verified December 11, 2026, 12:23 PM Pacific.

- Organization: `puma-poggle-the-lesser`
- Project: `default`
- Existing identity: `durable-agent`; no new identity or project created.
- Repository: https://github.com/diagridio/catalyst-quickstarts
- Commit: `78696d1e2389b32f7ff55646aef5aea1e7fe7ef7`
- Local folder: `.local/careerflow-reference/catalyst-quickstarts/agents/langgraph`
- Quickstart tests: `uv run --locked --with pytest pytest test_fake_model.py -q` — **10 passed**, one upstream pytest deprecation warning.
- Dependencies: original `uv.lock`, Python 3.12.14, `diagrid==0.5.0`.

## Configuration and execution

Both development YAML `appID` values changed from `schedule-planner` to `durable-agent`. The graph's descriptive name remains `schedule-planner`; its live registry record confirms `app_id=durable-agent`. The authenticated connection tool supplied the Dapr connection to an ignored `.env`, including `DAPR_APP_ID=durable-agent`.

Instead of creating the README's example project or logging in again through the CLI, the sample was launched directly with those existing connection values:

```powershell
cd .local/careerflow-reference/catalyst-quickstarts/agents/langgraph
.\.venv\Scripts\python.exe -m uvicorn crash_test:app --host 127.0.0.1 --port 8001 --env-file .env
```

This runs the README's original crash graph, with its default 10-second middle activity. The server is restricted to loopback. Worker PID observed in the server log: `5216`. A redundant startup attempt exited because port 8001 was already bound; it submitted no workflow. Only one baseline POST was sent:

```powershell
Invoke-RestMethod -Method Post -Uri 'http://127.0.0.1:8001/crash/run' -ContentType 'application/json' -Body '{"id":"crash-mxjfb7lcllew","topic":"company gala on March 15"}'
```

`kill_after_seconds` was omitted. No crash was triggered.

## Observed result

Workflow `crash-mxjfb7lcllew` completed in **11,380 ms**, with three scheduled and completed activities and no failed activity in the returned history. The endpoint returned all three venue/booking fixture results and `message: null`.

The workflow ran on real Diagrid infrastructure. Its venue checks and booking confirmation are canned demo outputs; no venue was contacted or booked. This is a successful baseline, not yet proof of crash recovery.

[Open this run in Diagrid](https://catalyst.diagrid.io/workflows/durable-agent/crash-mxjfb7lcllew?org=f92dbaa2-9474-4a87-9157-478b6278d4bd&project=default).

Full returned metadata is in [evidence/diagrid-baseline.json](evidence/diagrid-baseline.json). The organization's metadata-sharing mode withholds input/output payloads in that record. History signing is disabled (`unsigned`), so this is not a signed export. The local endpoint response and worker logs are retained in the ignored quickstart directory as `baseline-response.json` and `baseline-worker.*.log`.

After this baseline, the user authorized the self-crash and automatic restart steps. Both completed; see `DIAGRID_RECOVERY.md`. The replacement worker remains available on port 8001.
