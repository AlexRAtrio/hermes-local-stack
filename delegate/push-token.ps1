# Copies DELEGATE_TOKEN (and BLABLADOR_API_KEY, if set) from .env into the hermes-box container (root-only
# files in the delegate-data volume) and restarts it. Run after new-token.ps1, after changing the Blablador
# key, or after recreating the volume.
$ErrorActionPreference = 'Stop'
$line = Get-Content (Join-Path $PSScriptRoot '.env') | Where-Object { $_ -like 'DELEGATE_TOKEN=*' } | Select-Object -First 1
if (-not $line) { throw 'No DELEGATE_TOKEN in .env: run new-token.ps1 first.' }
$token = ($line -split '=', 2)[1].Trim()
# Through stdin, not the command line (other processes in the container could see arguments).
$OutputEncoding = New-Object System.Text.UTF8Encoding $false
# (No quotes inside the sh command: Windows PowerShell mangles them. The server strips BOM/newlines.)
$token | docker exec -i hermes-box sh -c 'umask 077; cat > /app/data/token'
if ($LASTEXITCODE -ne 0) { throw 'Could not write the token: is the hermes-box container running?' }
$bb = Get-Content (Join-Path $PSScriptRoot '.env') | Where-Object { $_ -like 'BLABLADOR_API_KEY=*' } | Select-Object -First 1
$bbKey = if ($bb) { ($bb -split '=', 2)[1].Trim().Trim('"') } else { '' }
if ($bbKey -and $bbKey -notlike 'replace-with*') {
    $bbKey | docker exec -i hermes-box sh -c 'umask 077; cat > /app/data/blablador_key'
    if ($LASTEXITCODE -ne 0) { throw 'Could not write the Blablador key.' }
    $note = ' and the Blablador key'
} else { $note = '' }
docker restart hermes-box | Out-Null
Write-Host "Token$note copied into hermes-box and the container restarted."
