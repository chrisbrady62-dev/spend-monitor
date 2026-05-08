# Registers Windows Task Scheduler entries for spend-monitor.
#
# Two tasks:
#   spend-monitor-pull    - every 2 hours, runs pull_transactions.py
#   spend-monitor-report  - daily at 08:00 and 18:00 local time, runs send_report.py
#
# Idempotent: re-running unregisters and re-registers cleanly.
# Triggers fire at LOCAL system time. Confirm Get-TimeZone matches the
# TIMEZONE in .env (currently America/Phoenix). If you ever change the
# system TZ, re-run this script.
#
# Usage (from project root):
#     powershell -ExecutionPolicy Bypass -File scripts\register_tasks.ps1
#
# To remove:
#     powershell -ExecutionPolicy Bypass -File scripts\register_tasks.ps1 -Unregister

[CmdletBinding()]
param(
    [string]$ProjectRoot = "",
    [string]$UvPath = "$env:APPDATA\Python\Python314\Scripts\uv.exe",
    [switch]$Unregister
)

$ErrorActionPreference = "Stop"

if (-not $ProjectRoot) {
    $ProjectRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
}
$ProjectRoot = (Resolve-Path $ProjectRoot).Path

$TaskNames = @("spend-monitor-pull", "spend-monitor-report")

function Remove-OurTasks {
    foreach ($name in $TaskNames) {
        if (Get-ScheduledTask -TaskName $name -ErrorAction SilentlyContinue) {
            Unregister-ScheduledTask -TaskName $name -Confirm:$false
            Write-Host "Removed: $name"
        }
    }
}

if ($Unregister) {
    Remove-OurTasks
    Write-Host "Unregister complete."
    return
}

if (-not (Test-Path $UvPath)) {
    Write-Error "uv.exe not found at $UvPath. Pass -UvPath <path> or install uv (pip install uv)."
    exit 1
}

Write-Host "Project root: $ProjectRoot"
Write-Host "uv:           $UvPath"
Write-Host ""

$settings = New-ScheduledTaskSettingsSet `
    -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries `
    -StartWhenAvailable `
    -ExecutionTimeLimit (New-TimeSpan -Minutes 10)

$principal = New-ScheduledTaskPrincipal `
    -UserId "$env:USERDOMAIN\$env:USERNAME" `
    -LogonType Interactive `
    -RunLevel Limited

function Register-One {
    param(
        [string]$Name,
        [string]$Script,
        [array]$Triggers,
        [string]$Description
    )

    $action = New-ScheduledTaskAction `
        -Execute $UvPath `
        -Argument "run python $Script" `
        -WorkingDirectory $ProjectRoot

    if (Get-ScheduledTask -TaskName $Name -ErrorAction SilentlyContinue) {
        Unregister-ScheduledTask -TaskName $Name -Confirm:$false
    }

    Register-ScheduledTask `
        -TaskName $Name `
        -Action $action `
        -Trigger $Triggers `
        -Settings $settings `
        -Principal $principal `
        -Description $Description | Out-Null

    Write-Host "Registered: $Name"
}

# Pull every 2 hours. Task Scheduler caps RepetitionDuration at ~9999 days
# (~27 years). Use that as the "indefinite" stand-in.
$pullTrigger = New-ScheduledTaskTrigger `
    -Once -At "00:00" `
    -RepetitionInterval (New-TimeSpan -Hours 2) `
    -RepetitionDuration (New-TimeSpan -Days 9999)

Register-One `
    -Name "spend-monitor-pull" `
    -Script "pull_transactions.py" `
    -Triggers @($pullTrigger) `
    -Description "Pull Plaid transactions every 2 hours."

# Report at 08:00 and 18:00 local
$morning = New-ScheduledTaskTrigger -Daily -At "08:00"
$evening = New-ScheduledTaskTrigger -Daily -At "18:00"

Register-One `
    -Name "spend-monitor-report" `
    -Script "send_report.py" `
    -Triggers @($morning, $evening) `
    -Description "Send spending digest at 8am and 6pm local time."

Write-Host ""
Write-Host "Done. Inspect:"
Write-Host "  Get-ScheduledTask -TaskName 'spend-monitor-*'"
Write-Host ""
Write-Host "Test-fire one immediately:"
Write-Host "  Start-ScheduledTask -TaskName 'spend-monitor-pull'"
Write-Host ""
Write-Host "Tail logs while a task runs:"
Write-Host "  Get-Content logs\spend_monitor.log -Wait -Tail 20"
