# Creates the desktop shortcuts and their icons:
#   "Hermes model"     click: load / unload the model in Ollama
#   "Hermes (sandbox)" opens an interactive Hermes session inside the hermes-box container
$root = $PSScriptRoot
$assets = Join-Path $root 'assets'
New-Item -ItemType Directory -Force $assets | Out-Null
Add-Type -AssemblyName System.Drawing

function New-Icon($path, $color) {
    # 256x256 PNG wrapped in a one-image .ico (Windows Vista+ format).
    $bmp = New-Object System.Drawing.Bitmap 256, 256
    $g = [System.Drawing.Graphics]::FromImage($bmp)
    $g.SmoothingMode = 'AntiAlias'; $g.TextRenderingHint = 'AntiAliasGridFit'
    $g.FillEllipse((New-Object System.Drawing.SolidBrush $color), 8, 8, 240, 240)
    $font = New-Object System.Drawing.Font('Segoe UI', 120, [System.Drawing.FontStyle]::Bold, [System.Drawing.GraphicsUnit]::Pixel)
    $fmt = New-Object System.Drawing.StringFormat; $fmt.Alignment = 'Center'; $fmt.LineAlignment = 'Center'
    $g.DrawString('H', $font, [System.Drawing.Brushes]::White, (New-Object System.Drawing.RectangleF 0, 4, 256, 256), $fmt)
    $g.Dispose()
    $ms = New-Object System.IO.MemoryStream
    $bmp.Save($ms, [System.Drawing.Imaging.ImageFormat]::Png); $bmp.Dispose()
    $png = $ms.ToArray()
    $out = New-Object System.IO.MemoryStream
    $w = New-Object System.IO.BinaryWriter $out
    $w.Write([UInt16]0); $w.Write([UInt16]1); $w.Write([UInt16]1)           # header: icon, 1 image
    $w.Write([Byte]0); $w.Write([Byte]0); $w.Write([Byte]0); $w.Write([Byte]0) # 256x256, no palette
    $w.Write([UInt16]1); $w.Write([UInt16]32); $w.Write([UInt32]$png.Length); $w.Write([UInt32]22)
    $w.Write($png); $w.Flush()
    [System.IO.File]::WriteAllBytes($path, $out.ToArray())
}

New-Icon (Join-Path $assets 'model-on.ico') ([System.Drawing.Color]::FromArgb(22, 163, 74))    # green: loaded
New-Icon (Join-Path $assets 'model-off.ico') ([System.Drawing.Color]::FromArgb(115, 115, 115)) # gray: unloaded
New-Icon (Join-Path $assets 'sandbox.ico') ([System.Drawing.Color]::FromArgb(37, 99, 235))    # blue: Hermes session

$loaded = $false
try { $loaded = [bool]((Invoke-RestMethod http://127.0.0.1:11434/api/ps -TimeoutSec 5).models | Where-Object { $_.name -like 'qwen3.6-agent*' }) } catch {}

$lnk = Join-Path ([Environment]::GetFolderPath('Desktop')) 'Hermes model.lnk'
$s = (New-Object -ComObject WScript.Shell).CreateShortcut($lnk)
$s.TargetPath = "$env:SystemRoot\System32\WindowsPowerShell\v1.0\powershell.exe"
$s.Arguments = "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$(Join-Path $root 'toggle-model.ps1')`""
$s.WorkingDirectory = $root
$s.WindowStyle = 7   # start minimized
$s.Description = 'Load / unload the Hermes model (qwen3.6-agent)'
$s.IconLocation = (Join-Path $assets $(if ($loaded) { 'model-on.ico' } else { 'model-off.ico' })) + ',0'
$s.Save()
Write-Host "Created $lnk"

$lnk = Join-Path ([Environment]::GetFolderPath('Desktop')) 'Hermes (sandbox).lnk'
$s = (New-Object -ComObject WScript.Shell).CreateShortcut($lnk)
$s.TargetPath = "$env:SystemRoot\System32\WindowsPowerShell\v1.0\powershell.exe"
$s.Arguments = '-NoProfile -Command "docker exec -it -w /opt/data/workspace hermes-box hermes; if ($LASTEXITCODE) { Read-Host ''Is Docker Desktop running? Press Enter to close'' }"'
$s.WorkingDirectory = $root
$s.Description = 'Interactive Hermes Agent inside the isolated hermes-box container'
$s.IconLocation = (Join-Path $assets 'sandbox.ico') + ',0'
$s.Save()
Write-Host "Created $lnk"