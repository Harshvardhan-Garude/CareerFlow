$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath (Split-Path -Parent $PSScriptRoot)
$uvCommand = Get-Command uv -ErrorAction SilentlyContinue
if ($uvCommand) { $careerUv = $uvCommand.Source }
elseif (Test-Path -LiteralPath '..\.local\careerflow-reference\catalyst-quickstarts\agents\langgraph\.venv\Scripts\uv.exe') {
    $careerUv = (Resolve-Path '..\.local\careerflow-reference\catalyst-quickstarts\agents\langgraph\.venv\Scripts\uv.exe').Path
} else {
    python -m venv .venv
    if ($LASTEXITCODE -ne 0) { throw 'Python 3.11–3.13 is required.' }
    & '.\.venv\Scripts\python.exe' -m pip install uv
    if ($LASTEXITCODE -ne 0) { throw 'Could not install uv.' }
    $careerUv = '.\.venv\Scripts\uv.exe'
}
& $careerUv sync --locked
if ($LASTEXITCODE -ne 0) { throw 'Dependency installation failed.' }
Write-Output 'Dependencies installed. Use scripts/Start.ps1 -Local -Demo for the offline simulator.'
Write-Output 'For Diagrid, copy .env.example to private .env and supply the existing identity connection.'
