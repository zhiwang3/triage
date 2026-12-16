param(
    [int]$HttpsPort = 8443,
    [int]$DefaultPort = 8765,
    [switch]$NoTailscale
)

$ErrorActionPreference = "Stop"
$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$DataDir = if ($env:TRIAGE_DATA) { $env:TRIAGE_DATA } else { Join-Path $RepoRoot "data" }
$PortFile = Join-Path $DataDir "server.port"

function Test-TriageHealth([int]$Port) {
    try {
        $resp = Invoke-RestMethod -Uri "http://127.0.0.1:$Port/healthz" -TimeoutSec 2
        return ($resp -and $resp.ok -eq $true)
    } catch {
        return $false
    }
}

function Find-Tailscale {
    $cmd = Get-Command tailscale -ErrorAction SilentlyContinue
    if ($cmd) { return $cmd.Source }
    $fallback = "C:\Program Files\Tailscale\tailscale.exe"
    if (Test-Path $fallback) { return $fallback }
    return $null
}

$BoundPort = $null
if (Test-Path $PortFile) {
    $raw = (Get-Content -Raw -Path $PortFile -ErrorAction SilentlyContinue).Trim()
    if ($raw -match '^\d+$') {
        $cand = [int]$raw
        if (Test-TriageHealth $cand) { $BoundPort = $cand }
    }
}
if (-not $BoundPort -and (Test-TriageHealth $DefaultPort)) {
    $BoundPort = $DefaultPort
}

if (-not $BoundPort) {
    $PyW = Join-Path $RepoRoot ".venv\Scripts\pythonw.exe"
    if (-not (Test-Path $PyW)) { $PyW = Join-Path $RepoRoot ".venv\Scripts\python.exe" }
    if (-not (Test-Path $PyW)) { throw "Virtualenv python not found under $RepoRoot\.venv\Scripts" }

    New-Item -ItemType Directory -Force -Path $DataDir | Out-Null
    Remove-Item $PortFile -Force -ErrorAction SilentlyContinue
    $env:TRIAGE_PORT = "$DefaultPort"
    $env:PYTHONUTF8 = "1"
    $OutLog = Join-Path $DataDir "server.out.log"
    $ErrLog = Join-Path $DataDir "server.err.log"
    Start-Process -FilePath $PyW -ArgumentList "-m", "triage", "serve" -WorkingDirectory $RepoRoot -WindowStyle Hidden -RedirectStandardOutput $OutLog -RedirectStandardError $ErrLog | Out-Null

    $deadline = (Get-Date).AddSeconds(15)
    while ((Get-Date) -lt $deadline) {
        Start-Sleep -Milliseconds 350
        if (Test-Path $PortFile) {
            $raw = (Get-Content -Raw -Path $PortFile -ErrorAction SilentlyContinue).Trim()
            if ($raw -match '^\d+$') {
                $cand = [int]$raw
                if (Test-TriageHealth $cand) {
                    $BoundPort = $cand
                    break
                }
            }
        }
    }
    if (-not $BoundPort) { throw "triage serve failed health check within 15s on port $DefaultPort+" }
}

$Health = Invoke-RestMethod -Uri "http://127.0.0.1:$BoundPort/healthz" -TimeoutSec 3
Write-Output ("HEALTHZ http://127.0.0.1:{0}/healthz => {1}" -f $BoundPort, ($Health | ConvertTo-Json -Compress))

if (-not $NoTailscale) {
    $ts = Find-Tailscale
    if (-not $ts) { throw "tailscale CLI not found" }
    & $ts serve --bg --https=$HttpsPort "http://127.0.0.1:$BoundPort"
    if ($LASTEXITCODE -ne 0) { throw "tailscale serve --https=$HttpsPort failed with exit code $LASTEXITCODE" }
    Write-Output "TAILSCALE_SERVE_STATUS:"
    & $ts serve status
}
