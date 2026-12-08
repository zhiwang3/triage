param(
    [string]$MorningTime = "07:00",
    [string]$NoonTime = "12:00",
    [string]$EveningTime = "20:30",
    [switch]$Remove
)

$ErrorActionPreference = "Stop"
$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$PyExe = Join-Path $RepoRoot ".venv\Scripts\python.exe"
$ReportsDir = Join-Path $RepoRoot "data\reports"
$TaskNames = @("TriageMorning", "TriageNoon", "TriageEvening")

if ($Remove) {
    foreach ($Name in $TaskNames) {
        Unregister-ScheduledTask -TaskName $Name -Confirm:$false -ErrorAction SilentlyContinue
        Write-Host "Removed scheduled task (if existed): $Name"
    }
    exit 0
}

if (-not (Test-Path $PyExe)) {
    throw "Virtualenv python not found: $PyExe"
}
New-Item -ItemType Directory -Force -Path $ReportsDir | Out-Null

$Tasks = @(
    @{ Name = "TriageMorning"; Window = "morning"; At = $MorningTime; Log = (Join-Path $ReportsDir "task_morning.log") },
    @{ Name = "TriageNoon";    Window = "noon";    At = $NoonTime;    Log = (Join-Path $ReportsDir "task_noon.log") },
    @{ Name = "TriageEvening"; Window = "evening"; At = $EveningTime; Log = (Join-Path $ReportsDir "task_evening.log") }
)

foreach ($T in $Tasks) {
    $Cmd = "`$ErrorActionPreference='Continue'; [Console]::OutputEncoding=[Text.UTF8Encoding]::new(`$false); `$env:PYTHONUTF8='1'; `$env:PYTHONIOENCODING='utf-8:replace'; Set-Location '$RepoRoot'; `"=== `$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss') ===`" | Out-File -FilePath '$($T.Log)' -Append -Encoding utf8; & '$PyExe' -W ignore::Warning -m triage run --window $($T.Window) 2>&1 | Out-File -FilePath '$($T.Log)' -Append -Encoding utf8; exit `$LASTEXITCODE"
    $Encoded = [Convert]::ToBase64String([Text.Encoding]::Unicode.GetBytes($Cmd))
    $Action = New-ScheduledTaskAction -Execute "powershell.exe" -Argument "-NoProfile -WindowStyle Hidden -EncodedCommand $Encoded" -WorkingDirectory $RepoRoot
    $Trigger = New-ScheduledTaskTrigger -Daily -At $T.At
    $Settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
    Register-ScheduledTask -TaskName $T.Name -Action $Action -Trigger $Trigger -Settings $Settings -Description "Personal Information Triage ($($T.Window))" -Force | Out-Null
    Write-Host "Registered $($T.Name): daily at $($T.At) -> $($T.Log)"
}
