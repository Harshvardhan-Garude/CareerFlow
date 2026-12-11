$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath (Split-Path -Parent $PSScriptRoot)
New-Item -ItemType Directory -Force -Path '.local' | Out-Null
& '.\.venv\Scripts\python.exe' -m pytest -q --basetemp .local/pytest-run
exit $LASTEXITCODE
