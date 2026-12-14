# Runs llama.cpp's llama-server on a model Ollama has already downloaded, so the two can be compared
# (bench.py llamacpp) without downloading anything. Stop Ollama's copy of the model first: both won't
# fit in 8 GB of VRAM. Ctrl+C stops the server.
#
#   .\llamacpp.ps1                                   # qwen3.5-9b-agent, 64K context, port 8090
#   .\llamacpp.ps1 -Extra '-ub','2048'               # pass extra llama-server flags
#   .\llamacpp.ps1 -Model C:\path\model-00001-of-00002.gguf   # a GGUF that isn't in Ollama
#
# By default it uses the llama-server.exe that ships inside Ollama (same llama.cpp Ollama runs). Set
# LLAMA_SERVER to the path of another build (e.g. a release from github.com/ggml-org/llama.cpp) to try that.
param(
    [string]$Model = 'qwen3.5-9b-agent',
    [int]$Port = 8090,
    [int]$Ctx = 65536,
    [string[]]$Extra = @()
)
$ErrorActionPreference = 'Stop'
$server = if ($env:LLAMA_SERVER) { $env:LLAMA_SERVER } else { Join-Path $env:LOCALAPPDATA 'Programs\Ollama\lib\ollama\llama-server.exe' }
if (-not (Test-Path $server)) { throw "llama-server.exe not found at $server (set LLAMA_SERVER)" }
if (-not $env:LLAMA_SERVER) {
    # Ollama keeps the GPU backend in a subfolder and loads it itself; without this the server runs on the CPU only.
    $cuda = Get-ChildItem (Join-Path (Split-Path $server) 'cuda_v*') -Directory | Sort-Object Name -Descending | Select-Object -First 1
    if ($cuda) {
        $env:GGML_BACKEND_PATH = Join-Path $cuda.FullName 'ggml-cuda.dll'
        $env:PATH = "$($cuda.FullName);$env:PATH"
    }
}

# The first FROM line of the Ollama model is the GGUF file with the weights (a second one, if any, is the vision projector).
# -Model can also be a .gguf path (for a split model, its -00001-of-0000N file; llama.cpp finds the rest).
$gguf = if ($Model -like '*.gguf') { $Model } else {
    (ollama show $Model --modelfile | Where-Object { $_ -like 'FROM *' } | Select-Object -First 1) -replace '^FROM ', '' }
if (-not $gguf -or -not (Test-Path $gguf)) { throw "no model file found for $Model (is it pulled?)" }

$serverArgs = @(
    '--model', $gguf, '--port', $Port, '--host', '127.0.0.1', '--no-webui',
    '-c', $Ctx, '-np', '1', '--flash-attn', 'on',
    '--jinja',                                   # the model's own chat template: tools and thinking parsed properly
    '--spec-type', 'draft-mtp', '--spec-draft-n-max', '2'   # the model's built-in draft heads, as Ollama uses them
) + $Extra
Write-Host "$server $($serverArgs -join ' ')"
$ErrorActionPreference = 'Continue'   # llama-server logs to stderr; PowerShell 5.1 would treat that as an error
& $server @serverArgs
