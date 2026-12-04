<#
Builds the MSIX icon set from desktop/assets/store/source/D-master.png (transparent, square, at least 1024 px).
The master is a copy of storage/brand-design/logo-icons/D-tile-master.png (the rounded dark-tile D, trimmed, 2026-12-03).
Writes Logo44/50/150 and Logo44.targetsize-N (plain and altform-unplated) into desktop/assets/store/.
Downscales by repeated halving so 16 and 32 px stay crisp. Run after replacing the master.
#>
[CmdletBinding()]
param()
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Drawing
$root = Join-Path $PSScriptRoot '..\assets\store' | Resolve-Path
$master = [Drawing.Bitmap]::FromFile((Join-Path $root 'source\D-master.png'))
try {
    # Square the master (an off-by-one export is trimmed from the right/bottom edge of empty margin).
    $edge = [Math]::Min($master.Width, $master.Height)
    function Resize-Square($bitmap, [int]$size) {
        $current = $bitmap
        while ($current.Width / 2 -ge $size -and $current.Width / 2 -ge $size * 1.0) {
            $half = [int][Math]::Floor($current.Width / 2)
            if ($half -lt $size) { break }
            $next = [Drawing.Bitmap]::new($half, $half, [Drawing.Imaging.PixelFormat]::Format32bppArgb)
            $g = [Drawing.Graphics]::FromImage($next)
            $g.InterpolationMode = 'HighQualityBicubic'; $g.PixelOffsetMode = 'HighQuality'; $g.SmoothingMode = 'HighQuality'
            $g.DrawImage($current, 0, 0, $half, $half); $g.Dispose()
            if ($current -ne $bitmap) { $current.Dispose() }
            $current = $next
        }
        $out = [Drawing.Bitmap]::new($size, $size, [Drawing.Imaging.PixelFormat]::Format32bppArgb)
        $g = [Drawing.Graphics]::FromImage($out)
        $g.InterpolationMode = 'HighQualityBicubic'; $g.PixelOffsetMode = 'HighQuality'; $g.SmoothingMode = 'HighQuality'
        $g.DrawImage($current, 0, 0, $size, $size); $g.Dispose()
        if ($current -ne $bitmap) { $current.Dispose() }
        $out
    }
    $square = [Drawing.Bitmap]::new($edge, $edge, [Drawing.Imaging.PixelFormat]::Format32bppArgb)
    $g = [Drawing.Graphics]::FromImage($square)
    $g.DrawImage($master, [Drawing.Rectangle]::new(0, 0, $edge, $edge), [Drawing.Rectangle]::new(0, 0, $edge, $edge), 'Pixel'); $g.Dispose()
    $targets = [ordered]@{}
    foreach ($s in 44, 50, 150) { $targets["Logo$s.png"] = $s }
    foreach ($s in 16, 24, 32, 48, 256) {
        $targets["Logo44.targetsize-$s.png"] = $s
        $targets["Logo44.targetsize-${s}_altform-unplated.png"] = $s
    }
    foreach ($name in $targets.Keys) {
        $bitmap = Resize-Square $square $targets[$name]
        $bitmap.Save((Join-Path $root $name), [Drawing.Imaging.ImageFormat]::Png)
        $bitmap.Dispose()
    }
    $square.Dispose()
} finally { $master.Dispose() }
Get-ChildItem $root -Filter *.png | Select-Object Name, Length
