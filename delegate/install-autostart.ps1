# Registers a Task Scheduler task that starts the Windows-side helper at logon (no console window):
# ollama-guard, keep-warm and keep-awake. Hermes and the delegate server run in the hermes-box container,
# which Docker Desktop starts at logon. The task also
# restarts the helper if it crashes, and lets it run on battery. Run again to update; see README to remove.
$root = $PSScriptRoot
$action = New-ScheduledTaskAction -Execute (Join-Path $root '.venv\Scripts\pythonw.exe') `
    -Argument 'host_helper.py' -WorkingDirectory $root
$trigger = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
    -ExecutionTimeLimit ([TimeSpan]::Zero) -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1) `
    -MultipleInstances IgnoreNew
Register-ScheduledTask -TaskName 'hermes-delegate' -Action $action -Trigger $trigger -Settings $settings `
    -Description 'hermes-delegate Windows helper: ollama-guard, keep-warm, keep-awake' -Force | Out-Null
Write-Host "Registered task 'hermes-delegate' (starts at logon). Start it now with: Start-ScheduledTask hermes-delegate"
