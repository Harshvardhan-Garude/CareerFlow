param([switch]$Local, [switch]$Demo, [switch]$AllowCrash, [int]$Port = 8010, [string]$DataDir)
$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath (Split-Path -Parent $PSScriptRoot)
if (-not (Test-Path -LiteralPath '.venv\Scripts\python.exe')) { throw 'Run scripts/Setup.ps1 first.' }
$savedCareerEnvironment = @{}
foreach ($setting in @('CAREERFLOW_WORKFLOW_MODE','CAREERFLOW_DATA_DIR','CAREERFLOW_DEMO','CAREERFLOW_REFERRAL_SECONDS','CAREERFLOW_FOLLOWUP_SECONDS','CAREERFLOW_ALLOW_CRASH')) {
    $savedCareerEnvironment[$setting] = [Environment]::GetEnvironmentVariable($setting, 'Process')
}
$env:CAREERFLOW_WORKFLOW_MODE = if ($Local) { 'local' } else { 'diagrid' }
if ($DataDir) { $env:CAREERFLOW_DATA_DIR = $DataDir }
elseif ($Local) { $env:CAREERFLOW_DATA_DIR = '.local/local-data' }
if ($Demo) {
    $env:CAREERFLOW_DEMO = 'true'
    if (-not $env:CAREERFLOW_REFERRAL_SECONDS) { $env:CAREERFLOW_REFERRAL_SECONDS = '20' }
    if (-not $env:CAREERFLOW_FOLLOWUP_SECONDS) { $env:CAREERFLOW_FOLLOWUP_SECONDS = '60' }
}
if ($AllowCrash) { $env:CAREERFLOW_ALLOW_CRASH = '1' }
$serverArgs = @('-m','uvicorn','careerflow.api:app','--host','127.0.0.1','--port',"$Port")
if (Test-Path -LiteralPath '.env') { $serverArgs += @('--env-file','.env') }
try {
    & '.\.venv\Scripts\python.exe' @serverArgs
    $careerExitCode = $LASTEXITCODE
} finally {
    foreach ($setting in $savedCareerEnvironment.Keys) {
        [Environment]::SetEnvironmentVariable($setting, $savedCareerEnvironment[$setting], 'Process')
    }
}
exit $careerExitCode
