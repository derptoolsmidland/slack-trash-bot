# Starts Trash Bot hidden in the background every time you log on to Windows.
# Re-running this script is safe: it replaces the existing task.
$ErrorActionPreference = 'Stop'
$here = $PSScriptRoot
$taskName = 'Trash Bot (Slack)'

$pythonw = Join-Path $here '.venv\Scripts\pythonw.exe'
if (-not (Test-Path $pythonw)) {
    throw "Missing $pythonw. Set up the virtual environment first (see README.md)."
}

$action = New-ScheduledTaskAction -Execute $pythonw -Argument '"trash_bot.py"' -WorkingDirectory $here
$trigger = New-ScheduledTaskTrigger -AtLogOn -User "$env:USERDOMAIN\$env:USERNAME"
$settings = New-ScheduledTaskSettingsSet `
    -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
    -ExecutionTimeLimit ([TimeSpan]::Zero) `
    -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1) `
    -MultipleInstances IgnoreNew

Register-ScheduledTask -TaskName $taskName -Action $action -Trigger $trigger -Settings $settings `
    -Description 'React with :wastebasket: in Slack to delete a message and its thread.' -Force | Out-Null
Write-Host "Registered '$taskName' to start at logon."

if (Test-Path (Join-Path $here '.env')) {
    Start-ScheduledTask -TaskName $taskName
    Write-Host "Started it now. Watch trash_bot.log to confirm it connected."
} else {
    Write-Host "No .env yet, so it wasn't started. Add your tokens, then run: Start-ScheduledTask -TaskName '$taskName'"
}
