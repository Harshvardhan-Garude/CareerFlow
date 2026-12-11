# Preferred starter baseline

Verified on 2026-12-11 before modifying or reusing any starter source.

| Item | Result |
| --- | --- |
| Repository | https://github.com/nasiko-ankit/brief-graph-diagrid |
| Commit | `5cbd9d32c5e452bab3ed7c1c05465a4e8a672e78` |
| Local reference checkout | `.local/careerflow-reference/brief-graph-diagrid` |
| Environment | Windows, Python 3.12.14, isolated checkout-local `.venv` |
| Dependency installation | Original `requirements-dev.txt` installed successfully without changes |
| Test command | `.\.venv\Scripts\python.exe -m pytest -q` |
| Result | **34 passed, 5 warnings in 22.55 seconds**; exit 0 |

The five warnings are upstream A2A protobuf deprecations: `label()` is deprecated in favor of `is_required()` or `is_repeated()`, emitted by `a2a/utils/proto_utils.py:303` during recovery-task tests.

The suite exercises the original brief workflow, replay-safe writes, approval and cancellation, crash markers, recovered A2A replies, scratch storage, telemetry flushing, and the Catalyst runner import. Its external services and crash/recovery outcomes are mocked; this test result does **not** establish live Catalyst recovery, real model/tool execution, or a deployed Nasiko integration.

The original source and requirements remain unchanged. No starter implementation has been copied into CareerFlow. See `RESEARCH.md` for the unresolved source-reuse permission and the separate official quickstart path.

## Reproduce

From the Hackathons workspace in PowerShell:

```powershell
Set-Location .local/careerflow-reference/brief-graph-diagrid
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe -m pytest -q
```

For a fresh environment, create `.venv` with Python 3.12 first. The requirements include version ranges, so future resolutions may differ. The exact resolved package list from this run is retained locally at `.local/careerflow-reference/starter-baseline-freeze.txt` (ignored reference evidence). Key resolved versions: Diagrid 0.5.4, Dapr 1.19.0, Dapr Agents 1.2.0, LangGraph 1.3.2, Relate 1.5.0, OpenTelemetry SDK 1.39.1, and pytest 9.2.0.
