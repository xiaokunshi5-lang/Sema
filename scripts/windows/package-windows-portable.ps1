[CmdletBinding()]
param()

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"
$target = "x86_64-pc-windows-msvc"
$root = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot "../..")).Path
$targetRoot = if ($env:CARGO_TARGET_DIR) { $env:CARGO_TARGET_DIR } else { Join-Path $root "src-tauri/target" }
if (-not [IO.Path]::IsPathRooted($targetRoot)) {
    $targetRoot = Join-Path $root $targetRoot
}
$build = Join-Path $targetRoot "$target/release"
$config = Get-Content -Raw -LiteralPath (Join-Path $root "src-tauri/tauri.conf.json") | ConvertFrom-Json
$version = [string]$config.version
if ($version -notmatch '^\d+\.\d+\.\d+(?:[-+][a-zA-Z0-9.-]+)?$') {
    throw "Invalid application version in the Tauri config."
}
$dist = Join-Path $root "dist"
$archive = Join-Path $dist "Sema_${version}_x64-portable.zip"
$sidecar = Join-Path $root "src-tauri/binaries/sema-sidecar-$target.exe"
$package = @(
    (Join-Path $build "sema.exe"),
    (Join-Path $root "LICENSE"),
    (Join-Path $root "THIRD_PARTY_NOTICES.md")
)
foreach ($file in ($package + @($sidecar))) {
    if (-not (Test-Path -LiteralPath $file -PathType Leaf)) {
        throw "Missing portable input $file. Run package-windows.ps1 first."
    }
}
[void](New-Item -ItemType Directory -Path $dist -Force)
$temporary = Join-Path $dist (".portable-" + [Guid]::NewGuid().ToString("N") + ".zip")
$staging = New-Item -ItemType Directory -Path (Join-Path $dist ([Guid]::NewGuid().ToString("N")))
$sidecarEntry = Join-Path $staging.FullName "sema-sidecar.exe"
try {
    Copy-Item -LiteralPath $sidecar -Destination $sidecarEntry
    Compress-Archive -LiteralPath ($package + @($sidecarEntry)) -DestinationPath $temporary -CompressionLevel Optimal
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    $inputs = $package + @($sidecarEntry)
    $zip = [IO.Compression.ZipFile]::OpenRead($temporary)
    try {
        if ($zip.Entries.Count -ne $inputs.Count) {
            throw "Portable ZIP contains an unexpected number of entries."
        }
        foreach ($file in $inputs) {
            $name = [IO.Path]::GetFileName($file)
            $entry = $zip.GetEntry($name)
            if ($null -eq $entry) {
                throw "Portable ZIP is missing its root entry $name."
            }
            $stream = $entry.Open()
            try {
                $source = if ($file -eq $sidecarEntry) { $sidecar } else { $file }
                if ((Get-FileHash -InputStream $stream).Hash -cne (Get-FileHash -LiteralPath $source).Hash) {
                    throw "Portable ZIP entry $name differs from the build input."
                }
            } finally {
                $stream.Dispose()
            }
        }
    } finally {
        $zip.Dispose()
    }
    Move-Item -LiteralPath $temporary -Destination $archive -Force
} finally {
    if (Test-Path -LiteralPath $sidecarEntry -PathType Leaf) {
        Remove-Item -LiteralPath $sidecarEntry
    }
    Remove-Item -LiteralPath $staging.FullName
    if (Test-Path -LiteralPath $temporary -PathType Leaf) {
        Remove-Item -LiteralPath $temporary
    }
}
Write-Output "Portable ZIP written to $archive"
