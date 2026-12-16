[CmdletBinding()]
param(
    [ValidateSet("account", "local_key", "local-key")]
    [string]$Edition = ""
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"
$target = "x86_64-pc-windows-msvc"
$root = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot "../..")).Path
$python = Join-Path $root ".venv-v2/Scripts/python.exe"
if ($env:PROCESSOR_ARCHITECTURE -ne "AMD64") {
    throw "Windows packaging requires an AMD64 host and x64 PowerShell."
}
if (-not (Test-Path -LiteralPath $python -PathType Leaf)) {
    throw "Run uv sync --frozen on Windows before building."
}

function Assert-StepSuccess([string]$Step) {
    if ($LASTEXITCODE -ne 0) {
        throw "$Step exited with status $LASTEXITCODE."
    }
}

function Resolve-HarryBuildEdition([string]$Requested) {
    $resolved = ""
    if ($Requested) {
        $resolved = if ($Requested -eq "local-key") { "local_key" } else { $Requested }
    }
    $environmentEdition = "$($env:HARRY_BUILD_EDITION)".Trim()
    if ($environmentEdition) {
        if ($environmentEdition -notin @("account", "local_key")) {
            throw "HARRY_BUILD_EDITION must be account or local_key."
        }
        if ($resolved -and $resolved -ne $environmentEdition) {
            throw "Edition conflict: HARRY_BUILD_EDITION=$environmentEdition, -Edition $resolved."
        }
        $resolved = $environmentEdition
    }
    if (-not $resolved) {
        $resolved = "account"
    }
    if ($resolved -notin @("account", "local_key")) {
        throw "Build edition must be account or local_key."
    }
    return $resolved
}

$editionValue = Resolve-HarryBuildEdition $Edition
$editionKey = $editionValue.Replace("_", "-")
$env:HARRY_BUILD_EDITION = $editionValue
$env:VITE_HARRY_EDITION = $editionValue
$targetRoot = if ($env:CARGO_TARGET_DIR) { $env:CARGO_TARGET_DIR } else { Join-Path $root "src-tauri/target" }
if (-not [IO.Path]::IsPathRooted($targetRoot)) {
    $targetRoot = Join-Path $root $targetRoot
}
$build = Join-Path $targetRoot "$target/release"
$manifest = Get-Content -Raw -LiteralPath (Join-Path $root "src-tauri/tauri.conf.json") | ConvertFrom-Json
$version = [string]$manifest.version
if ($version -notmatch '^\d+\.\d+\.\d+(?:[-+][a-zA-Z0-9.-]+)?$') {
    throw "Invalid application version in the Tauri config."
}

Push-Location -LiteralPath $root
try {
    npm.cmd --prefix frontend run build
    Assert-StepSuccess "Frontend build"
    & $python scripts/build_sidecar.py --platform windows --edition $editionValue
    Assert-StepSuccess "Windows Sidecar build"
    & $python -m scripts.smoke_windows_sidecar --edition $editionValue
    Assert-StepSuccess "Packaged Sidecar smoke"
    & npx.cmd --yes @tauri-apps/cli@2.9.4 build --target $target --bundles nsis --ci --config src-tauri/tauri.windows.bundle.conf.json -- --locked
    Assert-StepSuccess "Tauri NSIS build"

    $nsisDir = Join-Path $build "bundle/nsis"
    $installer = Get-ChildItem -LiteralPath $nsisDir -File -Filter "*_${version}_x64-setup.exe" |
        Sort-Object LastWriteTime -Descending |
        Select-Object -First 1
    if ($null -eq $installer) {
        throw "Tauri did not produce an NSIS installer under $nsisDir."
    }
    $dist = Join-Path $root "dist"
    [void](New-Item -ItemType Directory -Path $dist -Force)
    $artifact = Join-Path $dist "HARRY.Translate_${version}_x64-${editionKey}-setup.exe"
    Copy-Item -LiteralPath $installer.FullName -Destination $artifact -Force
    & $python scripts/release/anti_ai_notice.py --target-dir $dist --edition $editionValue
    Assert-StepSuccess "AI usage notice packaging"
    Write-Output "NSIS installer written to $artifact (edition=$editionValue)"
} finally {
    Pop-Location
}
