# Formats, lints and tests both services inside Docker (no local Python needed).
# Usage: .\scripts\check.ps1            (all services, tested side by side)
#        .\scripts\check.ps1 tastebud   (one service)
#        .\scripts\check.ps1 importer -PytestArgs "-m live"
param(
    [string[]]$Services = @("tastebud", "importer"),
    [string]$PytestArgs = ""
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$started = Get-Date

foreach ($svc in $Services) {
    Write-Host "== ${svc}: building dev image" -ForegroundColor Cyan
    docker build --quiet --target dev -t "$svc-dev" -f "$root/$svc/Dockerfile" $root | Out-Null
    if ($LASTEXITCODE) { exit $LASTEXITCODE }
}

# Each service's checks run in their own container at the same time; the output is
# shown per service once they're done.
$jobs = foreach ($svc in $Services) {
    Write-Host "== ${svc}: ruff format, ruff check, pytest" -ForegroundColor Cyan
    Start-Job -Name $svc -ArgumentList $root, $svc, $PytestArgs -ScriptBlock {
        param($root, $svc, $pytestArgs)
        $output = docker run --rm -v "${root}:/src" -w "/src/$svc" "$svc-dev" `
            sh -c "ruff format . && ruff check . && pytest $pytestArgs" 2>&1
        [pscustomobject]@{ Output = ($output | Out-String); Code = $LASTEXITCODE }
    }
}
$failed = 0
foreach ($job in $jobs) {
    $result = Receive-Job -Job $job -Wait -AutoRemoveJob
    Write-Host "== $($job.Name):" -ForegroundColor Cyan
    Write-Host $result.Output.TrimEnd()
    if ($result.Code) {
        Write-Host "== $($job.Name) failed (exit $($result.Code))" -ForegroundColor Red
        $failed = $result.Code
    }
}
$seconds = [int]((Get-Date) - $started).TotalSeconds
if ($failed) { exit $failed }
Write-Host "All checks passed in ${seconds}s." -ForegroundColor Green
