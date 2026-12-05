# Formats, lints and tests both services inside Docker (no local Python needed).
# Usage: .\scripts\check.ps1            (all services)
#        .\scripts\check.ps1 tastebud   (one service)
#        .\scripts\check.ps1 importer -PytestArgs "-m live"
param(
    [string[]]$Services = @("tastebud", "importer"),
    [string]$PytestArgs = ""
)

$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot

foreach ($svc in $Services) {
    Write-Host "== ${svc}: building dev image" -ForegroundColor Cyan
    docker build --quiet --target dev -t "$svc-dev" -f "$root/$svc/Dockerfile" $root | Out-Null
    if ($LASTEXITCODE) { exit $LASTEXITCODE }

    Write-Host "== ${svc}: ruff format, ruff check, pytest" -ForegroundColor Cyan
    docker run --rm -v "${root}:/src" -w "/src/$svc" "$svc-dev" `
        sh -c "ruff format . && ruff check . && pytest $PytestArgs"
    if ($LASTEXITCODE) { exit $LASTEXITCODE }
}

Write-Host "All checks passed." -ForegroundColor Green
