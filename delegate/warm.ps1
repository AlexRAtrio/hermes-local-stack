# Keep the Hermes model loaded in Ollama, or not.
#   .\warm.ps1 on       keep the model in .env's DELEGATE_MODEL loaded (the server re-checks every minute)
#   .\warm.ps1 off      unload it now and stop keeping it loaded (frees ~7.4 GB of RAM/VRAM)
#   .\warm.ps1 status   show the setting and what Ollama has loaded
# Tasks still work when it's off: the model loads on demand (~20 s) and unloads 5 min later.
param([Parameter(Mandatory)][ValidateSet('on', 'off', 'status')][string]$Mode)

$flag = Join-Path $PSScriptRoot 'data\warm.json'
New-Item -ItemType Directory -Force (Split-Path $flag) | Out-Null
$model = 'qwen3.5-9b-agent'
$envFile = Join-Path $PSScriptRoot '.env'
if (Test-Path $envFile) {
    $line = Get-Content $envFile | Where-Object { $_ -like 'DELEGATE_MODEL=*' } | Select-Object -First 1
    if ($line) { $model = ($line -split '=', 2)[1].Trim() }
}

switch ($Mode) {
    'on' {
        '{"enabled": true}' | Set-Content -Path $flag -Encoding ascii
        Write-Host "Keep-warm ON: $model will be loaded within a minute and kept loaded."
    }
    'off' {
        '{"enabled": false}' | Set-Content -Path $flag -Encoding ascii
        $body = @{ model = $model; keep_alive = 0 } | ConvertTo-Json -Compress
        try { Invoke-RestMethod http://127.0.0.1:11434/api/generate -Method Post -Body $body -ContentType 'application/json' | Out-Null } catch {}
        Write-Host "Keep-warm OFF: $model unloaded. Delegated tasks will load it on demand."
    }
    'status' {
        $on = $true
        if (Test-Path $flag) { $on = [bool]((Get-Content $flag -Raw | ConvertFrom-Json).enabled) }
        Write-Host ("Keep-warm: " + $(if ($on) { 'ON' } else { 'OFF' }) + " ($model)")
        try {
            $ps = (Invoke-RestMethod http://127.0.0.1:11434/api/ps).models
            if ($ps) { $ps | ForEach-Object { "  loaded: {0}  ({1:N1} GB)  until {2}" -f $_.name, ($_.size / 1GB), $_.expires_at } }
            else { '  nothing loaded' }
        } catch { '  Ollama is not running' }
    }
}
