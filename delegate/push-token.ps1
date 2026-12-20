# Copies DELEGATE_TOKEN (and BLABLADOR_API_KEY and ANTHROPIC_API_KEY, if set) from .env into the hermes-box
# container (root-only files in the delegate-data volume) and restarts it. Run after new-token.ps1, after changing
# a key, or after recreating the volume.
$ErrorActionPreference = 'Stop'
$line = Get-Content (Join-Path $PSScriptRoot '.env') | Where-Object { $_ -like 'DELEGATE_TOKEN=*' } | Select-Object -First 1
if (-not $line) { throw 'No DELEGATE_TOKEN in .env: run new-token.ps1 first.' }
$token = ($line -split '=', 2)[1].Trim()
# Through stdin, not the command line (other processes in the container could see arguments).
$OutputEncoding = New-Object System.Text.UTF8Encoding $false
# (No quotes inside the sh command: Windows PowerShell mangles them. The server strips BOM/newlines.)
$token | docker exec -i hermes-box sh -c 'umask 077; cat > /app/data/token'
if ($LASTEXITCODE -ne 0) { throw 'Could not write the token: is the hermes-box container running?' }
$note = ''
foreach ($name in 'Blablador', 'Anthropic') {
    $var = $name.ToUpper() + '_API_KEY'
    $found = Get-Content (Join-Path $PSScriptRoot '.env') | Where-Object { $_ -like "$var=*" } | Select-Object -First 1
    $key = if ($found) { ($found -split '=', 2)[1].Trim().Trim('"') } else { '' }
    if (-not $key -or $key -like 'replace-with*') { continue }
    $key | docker exec -i hermes-box sh -c "umask 077; cat > /app/data/$($name.ToLower())_key"
    if ($LASTEXITCODE -ne 0) { throw "Could not write the $name key." }
    $note += " + $name key"
}
docker restart hermes-box | Out-Null
Write-Host "Token$note copied into hermes-box and the container restarted."
