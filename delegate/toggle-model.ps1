# Desktop toggle: load the Hermes model and keep it loaded, or unload it.
# Run by the "Hermes model" desktop shortcut (see make-shortcut.ps1). Same switch as warm.ps1.
$ErrorActionPreference = 'Stop'
$root = $PSScriptRoot
$model = 'qwen3.6-agent'
$envFile = Join-Path $root '.env'
if (Test-Path $envFile) {
    $line = Get-Content $envFile | Where-Object { $_ -like 'DELEGATE_MODEL=*' } | Select-Object -First 1
    if ($line) { $model = ($line -split '=', 2)[1].Trim() }
}
$shell = New-Object -ComObject WScript.Shell
function Show-Note($text, $seconds = 4, $icon = 64) { $shell.Popup($text, $seconds, 'Hermes model', $icon) | Out-Null }

function Set-ShortcutIcon($state) {
    $lnk = Join-Path ([Environment]::GetFolderPath('Desktop')) 'Hermes model.lnk'
    if (Test-Path $lnk) {
        $s = $shell.CreateShortcut($lnk)
        $s.IconLocation = (Join-Path $root "assets\model-$state.ico") + ',0'
        $s.Save()
    }
}

try {
    $loaded = (Invoke-RestMethod http://127.0.0.1:11434/api/ps -TimeoutSec 5).models |
        Where-Object { $_.name -eq $model -or $_.name -eq "$model`:latest" }
} catch {
    Show-Note "Ollama is not running. Start Ollama and try again." 6 48
    exit 1
}

if ($loaded) {
    & (Join-Path $root 'warm.ps1') off | Out-Null
    Set-ShortcutIcon 'off'
    Show-Note "Unloaded $model. RAM and GPU memory are free.`nHermes tasks still work; they load it on demand."
} else {
    & (Join-Path $root 'warm.ps1') on | Out-Null
    Show-Note "Loading $model (about 20 seconds)..." 3
    $body = @{ model = $model; keep_alive = -1 } | ConvertTo-Json -Compress
    try {
        Invoke-RestMethod http://127.0.0.1:11434/api/generate -Method Post -Body $body -ContentType 'application/json' -TimeoutSec 600 | Out-Null
        Set-ShortcutIcon 'on'
        Show-Note "$model is loaded and will stay loaded.`nClick again to unload it."
    } catch {
        Show-Note "Loading failed: $($_.Exception.Message)" 8 16
    }
}
