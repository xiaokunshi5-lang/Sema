[CmdletBinding()]
param(
    [switch]$Check
)

$ErrorActionPreference = "Stop"
$ProgressPreference = "SilentlyContinue"

$Root = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
Set-Location -LiteralPath $Root

if ([System.Runtime.InteropServices.RuntimeInformation]::OSArchitecture -ne [System.Runtime.InteropServices.Architecture]::X64) {
    throw "Windows x64 runner is required."
}

$Python = $null
$Candidates = @()
if ($env:HARRY_PYTHON) {
    $Candidates += $env:HARRY_PYTHON
}
$Candidates += @(
    (Join-Path $Root ".venv-v2\Scripts\python.exe"),
    (Join-Path $Root ".venv\Scripts\python.exe"),
    "python"
)
foreach ($Candidate in $Candidates) {
    if ($Candidate -eq "python") {
        $Command = Get-Command python -ErrorAction SilentlyContinue
        if ($Command) {
            $Python = $Command.Source
            break
        }
    } elseif (Test-Path -LiteralPath $Candidate) {
        $Python = $Candidate
        break
    }
}
if (-not $Python) {
    throw "Python 3.12 was not found."
}

if ($Check) {
    & $Python (Join-Path $Root "scripts\build_sidecar.py") --check
    if ($LASTEXITCODE -ne 0) {
        exit $LASTEXITCODE
    }
    $ConfPath = Join-Path $Root "src-tauri\tauri.windows.conf.json"
    if (-not (Test-Path -LiteralPath $ConfPath)) {
        throw "Missing Windows Tauri configuration."
    }
    $Conf = Get-Content -LiteralPath $ConfPath -Raw | ConvertFrom-Json
    if (-not ($Conf.bundle.targets -contains "nsis")) {
        throw "Windows Tauri configuration must target NSIS."
    }
    if (-not ($Conf.bundle.externalBin -contains "binaries/harry-sidecar")) {
        throw "Windows Tauri configuration must bundle the sidecar."
    }
    Write-Host "WINDOWS-PACKAGE-CHECK PASS"
    exit 0
}

$SidecarName = "harry-sidecar-x86_64-pc-windows-msvc.exe"
$SidecarPath = Join-Path $Root "src-tauri\binaries\$SidecarName"

Write-Host ">> Building frontend"
& npm --prefix (Join-Path $Root "frontend") run build
if ($LASTEXITCODE -ne 0) {
    throw "Frontend build failed."
}

Write-Host ">> Building Windows sidecar"
& $Python (Join-Path $Root "scripts\build_sidecar.py") --output $SidecarPath
if ($LASTEXITCODE -ne 0) {
    throw "Sidecar build failed."
}

Write-Host ">> Building Windows installer"
$CargoCommand = Get-Command cargo -ErrorAction SilentlyContinue
$UseCargoTauri = $false
if ($CargoCommand) {
    & cargo tauri --version *> $null
    $UseCargoTauri = ($LASTEXITCODE -eq 0)
}
Push-Location -LiteralPath (Join-Path $Root "src-tauri")
try {
    if ($UseCargoTauri) {
        & cargo tauri build --target x86_64-pc-windows-msvc --config tauri.windows.conf.json
    } else {
        & npx --yes "@tauri-apps/cli@2.9.4" build --target x86_64-pc-windows-msvc --config tauri.windows.conf.json
    }
    if ($LASTEXITCODE -ne 0) {
        throw "Tauri Windows build failed."
    }
} finally {
    Pop-Location
}

$ReleaseDir = Join-Path $Root "src-tauri\target\x86_64-pc-windows-msvc\release"
$AppExe = Join-Path $ReleaseDir "harry-translate.exe"
$CargoAppExe = Join-Path $ReleaseDir "harry-translate-mac.exe"
if (-not (Test-Path -LiteralPath $AppExe) -and (Test-Path -LiteralPath $CargoAppExe)) {
    Copy-Item -LiteralPath $CargoAppExe -Destination $AppExe -Force
}
$NsisDir = Join-Path $ReleaseDir "bundle\nsis"
if (-not (Test-Path -LiteralPath $AppExe)) {
    throw "Missing built application: $AppExe"
}
$Installer = Get-ChildItem -LiteralPath $NsisDir -Filter "*.exe" -File -ErrorAction SilentlyContinue |
    Sort-Object LastWriteTime -Descending |
    Select-Object -First 1
if (-not $Installer) {
    throw "Missing NSIS installer under $NsisDir"
}

$VersionLine = Select-String -LiteralPath (Join-Path $Root "pyproject.toml") -Pattern '^version\s*=\s*"([^"]+)"' |
    Select-Object -First 1
if (-not $VersionLine) {
    throw "Could not read package version."
}
$Version = $VersionLine.Matches[0].Groups[1].Value
$DistDir = Join-Path $Root "dist"
$StageDir = Join-Path $DistDir "windows-portable-stage"
New-Item -ItemType Directory -Path $DistDir -Force | Out-Null
if (Test-Path -LiteralPath $StageDir) {
    $ResolvedStage = (Resolve-Path -LiteralPath $StageDir).Path
    if (-not $ResolvedStage.StartsWith($Root, [System.StringComparison]::OrdinalIgnoreCase)) {
        throw "Refusing to clean a staging directory outside the workspace."
    }
    Remove-Item -LiteralPath $ResolvedStage -Recurse -Force
}
New-Item -ItemType Directory -Path $StageDir -Force | Out-Null
Copy-Item -LiteralPath $AppExe -Destination (Join-Path $StageDir "harry-translate.exe")
Copy-Item -LiteralPath $SidecarPath -Destination (Join-Path $StageDir "harry-sidecar.exe")
Copy-Item -LiteralPath (Join-Path $Root "THIRD_PARTY_NOTICES.md") -Destination $StageDir

$PortableZip = Join-Path $DistDir "HARRY.Translate_${Version}_x64-portable.zip"
if (Test-Path -LiteralPath $PortableZip) {
    Remove-Item -LiteralPath $PortableZip -Force
}
Compress-Archive -Path (Join-Path $StageDir "*") -DestinationPath $PortableZip -CompressionLevel Optimal

Write-Host ">> Windows package complete"
Write-Host "Installer: $($Installer.FullName)"
Write-Host "Portable:  $PortableZip"
