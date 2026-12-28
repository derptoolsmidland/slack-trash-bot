# Stops Trash Bot and removes it from Windows startup.
$taskName = 'Trash Bot (Slack)'
Stop-ScheduledTask -TaskName $taskName -ErrorAction SilentlyContinue
Unregister-ScheduledTask -TaskName $taskName -Confirm:$false
Write-Host "Removed '$taskName'."
