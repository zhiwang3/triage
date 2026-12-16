param(
    [int]$HttpsPort = 8443,
    [switch]$DisableTailscale
)

$ErrorActionPreference = "Stop"
$StartupDir = [Environment]::GetFolderPath("Startup")
$VbsPath = Join-Path $StartupDir "TriageAutoStart.vbs"

if (Test-Path $VbsPath) {
    Remove-Item $VbsPath -Force
    Write-Output "AUTOSTART_REMOVED: $VbsPath"
} else {
    Write-Output "AUTOSTART_NOT_PRESENT: $VbsPath"
}

if ($DisableTailscale) {
    $cmd = Get-Command tailscale -ErrorAction SilentlyContinue
    $ts = if ($cmd) { $cmd.Source } elseif (Test-Path "C:\Program Files\Tailscale\tailscale.exe") { "C:\Program Files\Tailscale\tailscale.exe" } else { $null }
    if ($ts) {
        & $ts serve --https=$HttpsPort off
        Write-Output "TAILSCALE_HTTPS_OFF: $HttpsPort"
    }
}
