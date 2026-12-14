# Registers the "Deleterr Daily Run" Windows Task Scheduler task.
#
# The task runs Deleterr once a day (03:30 by default) using this folder's
# virtual environment and config\settings.yaml - the same command that
# install.ps1 sets up. It runs as the current user (Interactive/Limited,
# no admin rights needed), starts as soon as possible if the PC was off
# or asleep at the scheduled time, and wakes the PC for the run.
#
# Safe to re-run: an existing task with the same name is replaced
# (-Force), so editing the defaults below and re-running is how you
# change the schedule.
#
# Usage (from this folder, in PowerShell):
#   .\register-task.ps1
#   .\register-task.ps1 -At "04:00"     # different daily time
#
# To remove the task later:
#   Unregister-ScheduledTask -TaskName "Deleterr Daily Run" -Confirm:$false

param(
    [string]$TaskName = "Deleterr Daily Run",
    [string]$At = "03:30"
)

$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

function Fail($message) {
    Write-Host ""
    Write-Host "ERROR: $message" -ForegroundColor Red
    exit 1
}

# --- Prerequisites ---------------------------------------------------------
$deleterrExe = Join-Path $PSScriptRoot ".venv\Scripts\deleterr.exe"
if (-not (Test-Path $deleterrExe)) {
    Fail ".venv\Scripts\deleterr.exe was not found - run .\install.ps1 first."
}
$settings = Join-Path $PSScriptRoot "config\settings.yaml"
if (-not (Test-Path $settings)) {
    Fail "config\settings.yaml was not found - run .\install.ps1 first, then edit the config."
}

# --- Task definition -------------------------------------------------------
$action = New-ScheduledTaskAction `
    -Execute $deleterrExe `
    -Argument "--run-once --config `"$settings`"" `
    -WorkingDirectory $PSScriptRoot

$trigger = New-ScheduledTaskTrigger -Daily -At $At

$principal = New-ScheduledTaskPrincipal `
    -UserId "$env:USERDOMAIN\$env:USERNAME" `
    -LogonType Interactive `
    -RunLevel Limited

$taskSettings = New-ScheduledTaskSettingsSet -StartWhenAvailable -WakeToRun

Register-ScheduledTask `
    -TaskName $TaskName `
    -Action $action `
    -Trigger $trigger `
    -Principal $principal `
    -Settings $taskSettings `
    -Description "Deleterr daily run (registered from $PSScriptRoot)" `
    -Force | Out-Null

# --- Summary ---------------------------------------------------------------
Write-Host ""
Write-Host "Registered task '$TaskName': daily at $At" -ForegroundColor Green
Write-Host "  Runs: $deleterrExe --run-once --config $settings"
Write-Host "  Inspect it with: Get-ScheduledTask -TaskName `"$TaskName`""
Write-Host "  Remove it with:  Unregister-ScheduledTask -TaskName `"$TaskName`" -Confirm:`$false"
