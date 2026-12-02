# Adds "Hermes Console" to the Start menu (search "Hermes Console" or pin it to the taskbar).
# Clicking it starts the console in the background if it isn't running and opens it in your browser.
# No desktop icon: the desktop keeps only the green/gray "Hermes model" toggle.
$root = $PSScriptRoot
$pythonw = (Get-Command pythonw.exe -ErrorAction SilentlyContinue).Source
if (-not $pythonw -or $pythonw -like '*WindowsApps*') {
    $pythonw = Join-Path (Split-Path (Get-Command python.exe).Source) 'pythonw.exe'
}
if (-not (Test-Path $pythonw)) { throw "pythonw.exe not found; install Python 3.11+ from python.org" }

# Icon: purple circle with an H (256x256 PNG inside a .ico)
Add-Type -AssemblyName System.Drawing
$ico = Join-Path $root 'static\console.ico'
$bmp = New-Object System.Drawing.Bitmap 256, 256
$g = [System.Drawing.Graphics]::FromImage($bmp)
$g.SmoothingMode = 'AntiAlias'; $g.TextRenderingHint = 'AntiAliasGridFit'
$g.FillEllipse((New-Object System.Drawing.SolidBrush ([System.Drawing.Color]::FromArgb(109, 40, 217))), 8, 8, 240, 240)
$font = New-Object System.Drawing.Font('Segoe UI', 120, [System.Drawing.FontStyle]::Bold, [System.Drawing.GraphicsUnit]::Pixel)
$fmt = New-Object System.Drawing.StringFormat; $fmt.Alignment = 'Center'; $fmt.LineAlignment = 'Center'
$g.DrawString('H', $font, [System.Drawing.Brushes]::White, (New-Object System.Drawing.RectangleF 0, 4, 256, 256), $fmt)
$g.Dispose()
$ms = New-Object System.IO.MemoryStream
$bmp.Save($ms, [System.Drawing.Imaging.ImageFormat]::Png); $bmp.Dispose()
$png = $ms.ToArray()
$out = New-Object System.IO.MemoryStream
$w = New-Object System.IO.BinaryWriter $out
$w.Write([UInt16]0); $w.Write([UInt16]1); $w.Write([UInt16]1)
$w.Write([Byte]0); $w.Write([Byte]0); $w.Write([Byte]0); $w.Write([Byte]0)
$w.Write([UInt16]1); $w.Write([UInt16]32); $w.Write([UInt32]$png.Length); $w.Write([UInt32]22)
$w.Write($png); $w.Flush()
[System.IO.File]::WriteAllBytes($ico, $out.ToArray())

$lnk = Join-Path ([Environment]::GetFolderPath('Programs')) 'Hermes Console.lnk'
$s = (New-Object -ComObject WScript.Shell).CreateShortcut($lnk)
$s.TargetPath = $pythonw
$s.Arguments = "`"$(Join-Path $root 'console.py')`" --open"
$s.WorkingDirectory = $root
$s.Description = 'Hermes Console: status, model, token savings, chat with Hermes'
$s.IconLocation = "$ico,0"
$s.Save()
Write-Host "Created $lnk"
