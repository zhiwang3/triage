param(
    [int]$HttpsPort = 8443,
    [int]$DefaultPort = 8765
)

$ErrorActionPreference = "Stop"
$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$StartScript = Join-Path $RepoRoot "scripts\start_triage_tailscale.ps1"
if (-not (Test-Path $StartScript)) { throw "Missing script: $StartScript" }

$StartupDir = [Environment]::GetFolderPath("Startup")
New-Item -ItemType Directory -Force -Path $StartupDir | Out-Null
$VbsPath = Join-Path $StartupDir "TriageAutoStart.vbs"

$Cmd = "powershell.exe -NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File `"$StartScript`" -HttpsPort $HttpsPort -DefaultPort $DefaultPort"
$EscapedCmd = $Cmd.Replace('"', '""')
$VbsBody = "Set sh = CreateObject(`"WScript.Shell`")`r`nsh.Run `"$EscapedCmd`", 0, False`r`n"
[System.IO.File]::WriteAllText($VbsPath, $VbsBody, [System.Text.Encoding]::ASCII)
Write-Output "AUTOSTART_INSTALLED: $VbsPath"

& $StartScript -HttpsPort $HttpsPort -DefaultPort $DefaultPort
