[CmdletBinding()]
param(
    [Parameter(Mandatory)][string]$Path,
    [switch]$Repair
)

# A PE header can still point at an Authenticode signature that is no longer in
# the file (seen on VCRUNTIME140*.dll from the standalone Python toolchain).
# Windows loads such a file, but signing it fails with 0x800700C1, which is how
# the Microsoft Store rejects the whole package in pre-processing.
$ErrorActionPreference = 'Stop'
$extensions = '.exe', '.dll', '.pyd', '.node'
$broken = @(
    foreach ($file in Get-ChildItem -LiteralPath $Path -Recurse -File -Force |
        Where-Object { $_.Extension -in $extensions }) {
        $stream = [IO.File]::OpenRead($file.FullName)
        try {
            $reader = [IO.BinaryReader]::new($stream)
            if ($stream.Length -lt 64 -or $reader.ReadUInt16() -ne 0x5A4D) { continue }
            $stream.Position = 0x3C
            $pe = $reader.ReadUInt32()
            if ($pe + 26 -gt $stream.Length) { continue }
            $stream.Position = $pe
            if ($reader.ReadUInt32() -ne 0x4550) { continue }
            $optional = $pe + 24
            $stream.Position = $optional
            # Data directories start at 96 (PE32) or 112 (PE32+); entry 4 is the certificate table.
            $directories = if ($reader.ReadUInt16() -eq 0x20B) { 112 } else { 96 }
            $entry = $optional + $directories + 32
            if ($entry + 8 -gt $stream.Length) { continue }
            $stream.Position = $optional + $directories - 4
            if ($reader.ReadUInt32() -le 4) { continue }
            $stream.Position = $entry
            [long]$offset = $reader.ReadUInt32()
            [long]$size = $reader.ReadUInt32()
            if ($size -and $offset + $size -gt $stream.Length) {
                [pscustomobject]@{ File = $file.FullName; Entry = $entry }
            }
        } finally {
            $stream.Dispose()
        }
    }
)

if (-not $broken) { return }
if (-not $Repair) {
    throw "Signature table points outside the file (Store signing would fail): $($broken.File -join ', ')"
}
foreach ($item in $broken) {
    $stream = [IO.File]::Open($item.File, 'Open', 'ReadWrite')
    try {
        $stream.Position = $item.Entry
        $stream.Write([byte[]]::new(8), 0, 8)
    } finally {
        $stream.Dispose()
    }
    Write-Host "Cleared dangling signature table: $($item.File)"
}
