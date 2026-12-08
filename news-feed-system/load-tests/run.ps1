param(
    [ValidateRange(1, 1000)] [int]$Users = 1,
    [ValidatePattern('^[1-9][0-9]*(s|m)$')] [string]$Duration = '15s',
    [pscredential]$Credential
)

$ErrorActionPreference = 'Stop'
$previousToken = $env:NEWS_TEST_TOKEN
Push-Location (Split-Path -Parent $PSScriptRoot)
try {
    $gateway = docker compose ps --status running -q gateway
    if ($LASTEXITCODE -ne 0 -or -not $gateway) {
        throw 'Open Docker Desktop and start NewsAgent with docker compose up -d --wait.'
    }
    $binding = docker compose port gateway 80
    if ($LASTEXITCODE -ne 0 -or $binding -notmatch ':(\d+)$') {
        throw 'Could not find the localhost port published by the NewsAgent gateway.'
    }
    $port = $Matches[1]
    $network = docker inspect --format '{{.HostConfig.NetworkMode}}' $gateway
    if ($LASTEXITCODE -ne 0 -or -not $network) {
        throw 'Could not find the Docker network for the NewsAgent gateway.'
    }

    if (-not $Credential) {
        $Credential = Get-Credential -Message 'Enter your local NewsAgent username or email and password.'
    }
    if (-not $Credential) { throw 'A local NewsAgent account is required.' }
    $session = Invoke-RestMethod -Uri "http://localhost:$port/api/v1/auth/login" -Method Post `
        -ContentType 'application/json' -Body (@{
            identifier = $Credential.UserName
            password = $Credential.GetNetworkCredential().Password
        } | ConvertTo-Json)
    if (-not $session.access_token) { throw 'NewsAgent did not return a login token.' }

    $env:NEWS_TEST_TOKEN = $session.access_token
    Get-Content -Raw (Join-Path $PSScriptRoot 'feed.js') | docker run --rm -i --network $network `
        --env NEWS_TEST_TOKEN grafana/k6 run --vus $Users --duration $Duration -
    if ($LASTEXITCODE -ne 0) { throw "k6 exited with code $LASTEXITCODE. See its output above." }
}
finally {
    $env:NEWS_TEST_TOKEN = $previousToken
    Pop-Location
}
