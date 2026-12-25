param([ValidateSet('seed','check','status','remove','refresh')][string]$Action = 'status')
$ErrorActionPreference = 'Stop'
Push-Location (Split-Path -Parent $PSScriptRoot)
try {
    $api = docker compose ps --format '{{.Name}}' api
    if ($LASTEXITCODE -ne 0 -or $api -ne 'polygon-local-api-1') { throw 'Requires polygon-local-api-1' }
    $OutputEncoding = [Text.UTF8Encoding]::new($false)
    Get-Content -LiteralPath (Join-Path $PSScriptRoot 'demo_analytics.py') -Raw -Encoding utf8 |
        docker compose exec -T -e PYTHONPATH=/app api python -u - $Action
    if ($LASTEXITCODE -ne 0) { throw "Demo $Action failed." }
} finally {
    Pop-Location
}
