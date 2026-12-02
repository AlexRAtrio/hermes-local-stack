# Registers a Task Scheduler task that starts hermes-delegate at logon (no console window),
# restarts it if it crashes, and lets it run on battery. Run again to update; see README to remove.
$root = $PSScriptRoot
$action = New-ScheduledTaskAction -Execute (Join-Path $root '.venv\Scripts\pythonw.exe') `
    -Argument 'server.py' -WorkingDirectory $root
$trigger = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
    -ExecutionTimeLimit ([TimeSpan]::Zero) -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1) `
    -MultipleInstances IgnoreNew
Register-ScheduledTask -TaskName 'hermes-delegate' -Action $action -Trigger $trigger -Settings $settings `
    -Description 'MCP server that delegates research tasks to the local Hermes Agent' -Force | Out-Null
Write-Host "Registered task 'hermes-delegate' (starts at logon). Start it now with: Start-ScheduledTask hermes-delegate"
