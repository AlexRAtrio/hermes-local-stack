# Puts a fresh random DELEGATE_TOKEN (48 random bytes, base64url) in .env, creating .env if needed.
# Running it again replaces only the token (the model and other settings stay); update it in claude.ai afterwards.
$bytes = New-Object byte[] 48
[Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($bytes)
$token = [Convert]::ToBase64String($bytes).TrimEnd('=').Replace('+', '-').Replace('/', '_')
$envFile = Join-Path $PSScriptRoot '.env'
if (Test-Path $envFile) {
    $lines = @(Get-Content $envFile | Where-Object { $_ -notlike 'DELEGATE_TOKEN=*' })
    @("DELEGATE_TOKEN=$token") + $lines | Set-Content -Path $envFile -Encoding ascii
} else {
    @"
DELEGATE_TOKEN=$token
DELEGATE_PORT=8765
HERMES_HOME=C:\src\hermes-agent
DELEGATE_RUN_BUDGET_S=900
DELEGATE_MODEL=qwen3.5-9b-agent
"@ | Set-Content -Path $envFile -Encoding ascii
}
Write-Host "Wrote $envFile. Copy the token from that file into the claude.ai connector settings."
