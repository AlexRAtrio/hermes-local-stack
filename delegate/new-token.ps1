# Creates .env with a fresh random DELEGATE_TOKEN (48 random bytes, base64url).
# Running it again replaces the token; update it in claude.ai afterwards.
$bytes = New-Object byte[] 48
[Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($bytes)
$token = [Convert]::ToBase64String($bytes).TrimEnd('=').Replace('+', '-').Replace('/', '_')
$envFile = Join-Path $PSScriptRoot '.env'
@"
DELEGATE_TOKEN=$token
DELEGATE_PORT=8765
HERMES_HOME=C:\src\hermes-agent
DELEGATE_RUN_BUDGET_S=900
DELEGATE_MODEL=qwen3.6-agent
"@ | Set-Content -Path $envFile -Encoding ascii
Write-Host "Wrote $envFile. Copy the token from that file into the claude.ai connector settings."
