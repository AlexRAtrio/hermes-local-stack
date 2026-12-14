# Creates the "Hermes Console" shortcuts: on the desktop and in the Start menu.
# Clicking one starts the console in the background if it isn't running and opens it in your browser.
# The desktop icon shows the model's state, kept up to date by hermes-delegate's Windows helper:
# green H = model loaded in RAM, gray H = not loaded. Load / unload it in the console's Overview tab.
# Also removes the old "Hermes model" load/unload desktop shortcut, which the console replaces.
$root = $PSScriptRoot
$delegate = if ($env:HERMES_DELEGATE_DIR) { $env:HERMES_DELEGATE_DIR } else { Join-Path (Split-Path $PSScriptRoot) 'delegate' }
$assets = Join-Path $delegate 'assets'
if (-not (Test-Path (Join-Path $assets 'model-on.ico'))) { throw "Icons not found in $assets (delegate folder)" }

$pythonw = (Get-Command pythonw.exe -ErrorAction SilentlyContinue).Source
if (-not $pythonw -or $pythonw -like '*WindowsApps*') {
    $pythonw = Join-Path (Split-Path (Get-Command python.exe).Source) 'pythonw.exe'
}
if (-not (Test-Path $pythonw)) { throw "pythonw.exe not found; install Python 3.11+ from python.org" }

# Current state, so the icon is right from the start (the helper keeps it right afterwards).
$model = 'qwen3.5-9b-agent'
$envFile = Join-Path $delegate '.env'
if (Test-Path $envFile) {
    $line = Get-Content $envFile | Where-Object { $_ -like 'DELEGATE_MODEL=*' } | Select-Object -First 1
    if ($line) { $model = ($line -split '=', 2)[1].Trim() }
}
$loaded = $false
try {
    $names = (Invoke-RestMethod http://127.0.0.1:11434/api/ps -TimeoutSec 5).models.name
    $full = if ($model -like '*:*') { $model } else { "${model}:latest" }
    $loaded = [bool]($names | Where-Object { $_ -eq $full })
} catch {}
$icon = Join-Path $assets $(if ($loaded) { 'model-on.ico' } else { 'model-off.ico' })

$shell = New-Object -ComObject WScript.Shell
foreach ($folder in @([Environment]::GetFolderPath('Desktop'), [Environment]::GetFolderPath('Programs'))) {
    $lnk = Join-Path $folder 'Hermes Console.lnk'
    $s = $shell.CreateShortcut($lnk)
    $s.TargetPath = $pythonw
    $s.Arguments = "`"$(Join-Path $root 'console.py')`" --open"
    $s.WorkingDirectory = $root
    $s.Description = 'Hermes Console: status, load / unload and switch the model, token savings, chat with Hermes'
    $s.IconLocation = "$icon,0"
    $s.Save()
    Write-Host "Created $lnk"
}

# Start the console (in the background, no browser) at logon, so your other devices can reach it through
# Tailscale Serve even if you never click the icon here.
$s = $shell.CreateShortcut((Join-Path ([Environment]::GetFolderPath('Startup')) 'Hermes Console (background).lnk'))
$s.TargetPath = $pythonw
$s.Arguments = "`"$(Join-Path $root 'console.py')`""
$s.WorkingDirectory = $root
$s.Description = 'Starts hermes-console in the background at logon'
$s.Save()
Write-Host "Created the logon entry (Startup folder)"

$old = Join-Path ([Environment]::GetFolderPath('Desktop')) 'Hermes model.lnk'
if (Test-Path $old) { Remove-Item $old; Write-Host "Removed the old load/unload shortcut ($old)" }

# Tell Explorer about the changes, or the desktop may keep showing stale icons until it's refreshed (F5).
Add-Type -Namespace HermesConsole -Name Shell -MemberDefinition `
    '[DllImport("shell32.dll", CharSet=CharSet.Unicode)] public static extern void SHChangeNotify(int e, uint f, string a, IntPtr b);'
[HermesConsole.Shell]::SHChangeNotify(0x4, 0x5, $old, [IntPtr]::Zero)                                      # SHCNE_DELETE
[HermesConsole.Shell]::SHChangeNotify(0x1000, 0x5, [Environment]::GetFolderPath('Desktop'), [IntPtr]::Zero) # SHCNE_UPDATEDIR
[HermesConsole.Shell]::SHChangeNotify(0x08000000, 0, $null, [IntPtr]::Zero)                                # SHCNE_ASSOCCHANGED
