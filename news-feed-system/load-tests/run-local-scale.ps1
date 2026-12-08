param(
    [ValidateRange(1, 1000)] [int]$Readers = 1000,
    [ValidatePattern('^[a-zA-Z0-9_-]+$')] [string]$Label = 'baseline',
    [switch]$WarmCache
)

$ErrorActionPreference = 'Stop'
$runId = [guid]::NewGuid().ToString()
$reportName = "k6-$Label-$Readers-$runId.txt"
Push-Location (Split-Path -Parent $PSScriptRoot)
$fixtureReady = $false
try {
    $gateway = docker compose ps --status running -q gateway
    if ($LASTEXITCODE -ne 0 -or -not $gateway) { throw 'Start the local app with docker compose up -d --wait.' }
    $network = docker inspect --format '{{.HostConfig.NetworkMode}}' $gateway
    if ($LASTEXITCODE -ne 0 -or -not $network) { throw 'Could not find the gateway Docker network.' }

    $fixtures = Get-Content -Raw (Join-Path $PSScriptRoot 'local-fixtures.py')
    $sessions = $fixtures | docker compose exec -T auth-service python - seed $runId $Readers
    if ($LASTEXITCODE -ne 0) { throw 'Could not create temporary benchmark accounts.' }
    $fixtureReady = $true
    if ($WarmCache) {
        $fixtures | docker compose exec -T auth-service python - warm $runId $Readers
        if ($LASTEXITCODE -ne 0) { throw 'Could not prewarm Redis for the benchmark.' }
    }
    $tokenFile = New-TemporaryFile
    Set-Content -LiteralPath $tokenFile.FullName -Value $sessions -Encoding ascii

    Get-Content -Raw (Join-Path $PSScriptRoot 'feed.js') | docker run --rm -i --network $network `
        --mount "type=bind,source=$($tokenFile.FullName),target=/sessions.json,readonly" `
        --env NEWS_TEST_TOKEN_FILE=/sessions.json --env "NEWS_TEST_READERS=$Readers" `
        grafana/k6 run --no-color - | Tee-Object -FilePath $reportName
    $result = $LASTEXITCODE
    Write-Host "Saved the k6 summary to $reportName"
    if ($result -ne 0) { throw "k6 exited with code $result. See the saved report." }
}
finally {
    try {
        if ($tokenFile) { Remove-Item -LiteralPath $tokenFile.FullName }
        if ($fixtureReady) {
            $fixtures | docker compose exec -T auth-service python - cleanup $runId $Readers
            if ($LASTEXITCODE -ne 0) { throw "Could not remove benchmark accounts for run $runId." }
        }
    }
    finally { Pop-Location }
}
