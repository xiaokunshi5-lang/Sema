Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$env:PYTHONUTF8 = "1"

$InvocationArgs = @($args)
$ActionOrTarget = if ($InvocationArgs.Count -ge 1) { [string]$InvocationArgs[0] } else { "" }
$OptionFlag = if ($InvocationArgs.Count -ge 2) { [string]$InvocationArgs[1] } else { "" }

$ProjectRoot = (Get-Location).Path
$GitMode = $false
if (Get-Command git -ErrorAction SilentlyContinue) {
    $GitRootOutput = @(& git rev-parse --show-toplevel 2>$null)
    if ($LASTEXITCODE -eq 0 -and $GitRootOutput.Count -gt 0) {
        $ProjectRoot = (Resolve-Path -LiteralPath ([string]$GitRootOutput[0])).Path
        $GitMode = $true
        Set-Location -LiteralPath $ProjectRoot
    }
}

$RunId = (Get-Date -Format "yyyyMMdd_HHmmss") + "_" + $PID
$TmpParent = Join-Path $ProjectRoot ".tmp"

$BaseBranchConfig = ""
$WorkflowConfig = Join-Path $ProjectRoot ".agents/workflow.config"
if (Test-Path -LiteralPath $WorkflowConfig) {
    $configText = Get-Content -LiteralPath $WorkflowConfig -Raw
    $match = [regex]::Match($configText, '(?m)^\s*BASE_BRANCH\s*=\s*"?([^"\r\n]+)"?\s*$')
    if ($match.Success) {
        $BaseBranchConfig = $match.Groups[1].Value.Trim()
    }
}

$ProtectedAssets = @(
    ".env",
    ".env.*",
    "*.key",
    "*.pem",
    "*.token",
    ".venv",
    ".venv-*",
    "venv",
    "node_modules",
    "src-tauri/target",
    ".tmp",
    ".agents",
    "release",
    "dist",
    "logs",
    "exports",
    "glossary_bank",
    "config/user_settings.json",
    "config/glossary.json",
    ([string]([char]0x6B63) + [char]0x5F0F + [char]0x7248),
    ([string]([char]0x5F52) + [char]0x6863),
    "scripts",
    ".DS_Store",
    "tests/repro_*",
    "tests/test_repro_*"
)

$RuntimeFiles = @(
    ".env",
    ".env.local",
    ".env.development",
    ".env.production",
    "config/user_settings.json",
    "config/glossary.json"
)

$GitExcludes = @(
    ".env",
    ".env.*",
    "*.key",
    "*.pem",
    "*.token",
    ".venv",
    ".venv-*",
    "venv",
    ".tmp",
    "node_modules",
    "src-tauri/target",
    "dist",
    "release",
    "logs",
    "exports",
    "glossary_bank",
    "config/user_settings.json",
    "config/glossary.json",
    ".agents",
    "scripts",
    ".DS_Store"
)

function Show-Usage {
    Write-Host "Usage:"
    Write-Host "  .\scripts\rollback.ps1 <target-tag-or-commit>"
    Write-Host "  .\scripts\rollback.ps1 <target-tag-or-commit> --dry-run"
    Write-Host "  .\scripts\rollback.ps1 --list"
    exit 1
}

function Test-BranchExists {
    param([string]$BranchName)
    & git show-ref --verify --quiet "refs/heads/$BranchName" 2>$null
    return $LASTEXITCODE -eq 0
}

function Resolve-WorkBranch {
    $current = ""
    $currentOutput = @(& git symbolic-ref --short -q HEAD 2>$null)
    if ($LASTEXITCODE -eq 0 -and $currentOutput.Count -gt 0) {
        $current = [string]$currentOutput[0]
    }
    if (-not [string]::IsNullOrWhiteSpace($current) -and -not $current.StartsWith("rescue/")) {
        return $current
    }
    if (-not [string]::IsNullOrWhiteSpace($BaseBranchConfig) -and (Test-BranchExists $BaseBranchConfig)) {
        return $BaseBranchConfig
    }
    if (Test-BranchExists "main") {
        return "main"
    }
    if (Test-BranchExists "master") {
        return "master"
    }
    $branches = @(& git for-each-ref --format="%(refname:short)" refs/heads/)
    foreach ($branch in $branches) {
        if (-not ([string]$branch).StartsWith("rescue/")) {
            return [string]$branch
        }
    }
    return "main"
}

function Stop-ProjectResidents {
    if (-not (Get-Command Get-CimInstance -ErrorAction SilentlyContinue)) {
        return
    }
    try {
        $processes = Get-CimInstance Win32_Process -ErrorAction Stop
    } catch {
        return
    }
    $projectPrefix = $ProjectRoot.TrimEnd('\', '/') + [IO.Path]::DirectorySeparatorChar
    $projectArgument = '(?:^|[\s"])' + [regex]::Escape($ProjectRoot.TrimEnd('\', '/')) + '(?:[\\/\s"]|$)'
    foreach ($process in $processes) {
        $name = [string]$process.Name
        $executable = [string]$process.ExecutablePath
        $commandLine = [string]$process.CommandLine
        $insideProject = $executable.StartsWith($projectPrefix, [StringComparison]::OrdinalIgnoreCase)
        $projectProduct = $insideProject -and $name -match '^(sema-sidecar|harry-sidecar|Sema|HARRY Translate|harry-translate).*\.exe$'
        $projectPython = $name -match '^python(w)?\.exe$' -and
            $commandLine -match '(?:^|\s)-m\s+app\.main(?:\s|$)' -and (
            $insideProject -or $commandLine -match $projectArgument
        )
        if ($projectProduct -or $projectPython) {
            Stop-Process -Id ([int]$process.ProcessId) -Force -ErrorAction SilentlyContinue
        }
    }
}

function Invoke-RobocopyRestore {
    param(
        [string]$Source,
        [string]$Destination,
        [bool]$Mirror
    )
    if (-not (Get-Command robocopy -ErrorAction SilentlyContinue)) {
        throw "robocopy is required for non-Git snapshot restore"
    }
    $arguments = @(
        $Source,
        $Destination,
        "/COPY:DAT",
        "/R:1",
        "/W:1",
        "/XD",
        ".agents",
        ".venv",
        ".venv-v2",
        "node_modules",
        "src-tauri\target",
        "dist",
        "exports",
        "logs",
        ".tmp",
        "glossary_bank",
        "/XF",
        ".env",
        ".env.*",
        "*.key",
        "*.pem",
        "*.token",
        "config\user_settings.json",
        "config\glossary.json"
    )
    if ($Mirror) {
        $arguments += "/MIR"
    } else {
        $arguments += "/E"
    }
    & robocopy @arguments | Out-Null
    $code = $LASTEXITCODE
    if ($code -ge 8) {
        throw "robocopy failed with exit code $code"
    }
}

if (
    [string]::IsNullOrWhiteSpace($ActionOrTarget) -or
    $ActionOrTarget -in @("-h", "--help") -or
    $InvocationArgs.Count -gt 2
) {
    Show-Usage
}

if (-not $GitMode) {
    $SnapshotRoot = Join-Path $ProjectRoot ".agents/snapshots"
    if ($ActionOrTarget -in @("--list", "-l")) {
        Write-Host "Available directory snapshots ($SnapshotRoot):"
        if (Test-Path -LiteralPath $SnapshotRoot) {
            Get-ChildItem -LiteralPath $SnapshotRoot -Directory |
                Select-Object -ExpandProperty Name
        } else {
            Write-Host "  (none)"
        }
        exit 0
    }
    $TargetSnapshot = Join-Path $SnapshotRoot $ActionOrTarget
    if (-not (Test-Path -LiteralPath $TargetSnapshot -PathType Container)) {
        Write-Host "ERROR: snapshot not found: $TargetSnapshot"
        exit 1
    }
    if ($OptionFlag -eq "--dry-run") {
        Write-Host "DRY RUN: create snapshot rescue_$RunId and restore from $ActionOrTarget"
        exit 0
    }
    $RescueSnapshot = Join-Path $SnapshotRoot "rescue_$RunId"
    New-Item -ItemType Directory -Path $RescueSnapshot -Force | Out-Null
    Invoke-RobocopyRestore -Source ($ProjectRoot + "\") -Destination ($RescueSnapshot + "\") -Mirror $false
    Write-Host "Snapshot saved to $RescueSnapshot"
    Invoke-RobocopyRestore -Source ($TargetSnapshot + "\") -Destination ($ProjectRoot + "\") -Mirror $true
    Write-Host "Restored snapshot $ActionOrTarget"
    exit 0
}

if ($ActionOrTarget -in @("--list", "-l")) {
    Write-Host "Available tags:"
    @(& git tag -l) | Select-Object -Last 30
    Write-Host ""
    Write-Host "Rescue Branches:"
    @(& git branch --list "rescue/*")
    Write-Host ""
    Write-Host "Fix Attempts:"
    @(& git tag -l "fix-attempt/*") | Select-Object -Last 10
    exit 0
}

$TargetRef = $ActionOrTarget
& git rev-parse --verify "$TargetRef^{commit}" *> $null
if ($LASTEXITCODE -ne 0) {
    Write-Host "ERROR: target tag or commit not found: $TargetRef"
    exit 1
}

$CleanArguments = @("-fd")
foreach ($pattern in $ProtectedAssets) {
    $CleanArguments += @("-e", $pattern)
}

$HeadSha = (@(& git rev-parse --short HEAD) -join "").Trim()
$TargetSha = (@(& git rev-parse --short "$TargetRef^{commit}") -join "").Trim()
$RescueHeadBranch = "rescue/head_$RunId"
$RescueWipBranch = "rescue/wip_$RunId"

if ($OptionFlag -eq "--dry-run") {
    Write-Host "DRY RUN: no files or branches will be changed"
    Write-Host "  Lock HEAD $HeadSha at $RescueHeadBranch"
    $status = @(& git status --porcelain)
    if ($status.Count -gt 0) {
        Write-Host "  Save uncommitted work at $RescueWipBranch"
    } else {
        Write-Host "  Worktree is clean"
    }
    Write-Host "  Reset work branch to $TargetRef ($TargetSha)"
    Write-Host "  Untracked files selected for cleanup:"
    @(& git clean -n @CleanArguments) | ForEach-Object { Write-Host "    $_" }
    exit 0
}

if ($OptionFlag -ne "") {
    Show-Usage
}

$WorkBranch = Resolve-WorkBranch
$TemporaryBackup = Join-Path $TmpParent "rollback-runtime_$RunId"
New-Item -ItemType Directory -Path $TmpParent -Force | Out-Null
New-Item -ItemType Directory -Path $TemporaryBackup -Force | Out-Null
$ProtectedPatch = Join-Path $TemporaryBackup "protected-tracked.patch"

try {
    & git branch $RescueHeadBranch HEAD | Out-Null
    if ($LASTEXITCODE -ne 0) {
        throw "could not create $RescueHeadBranch"
    }
    Write-Host "Locked HEAD $HeadSha at $RescueHeadBranch"

    & git diff --binary "--output=$ProtectedPatch" HEAD -- `
        ".agents" `
        "scripts" `
        "glossary_bank" `
        "config/glossary.json" `
        "config/user_settings.json"
    if ($LASTEXITCODE -ne 0) {
        throw "could not capture tracked changes in protected paths"
    }

    foreach ($relative in $RuntimeFiles) {
        $source = Join-Path $ProjectRoot $relative
        if (Test-Path -LiteralPath $source -PathType Leaf) {
            $destination = Join-Path $TemporaryBackup $relative
            $parent = Split-Path -Parent $destination
            New-Item -ItemType Directory -Path $parent -Force | Out-Null
            Copy-Item -LiteralPath $source -Destination $destination -Force
        }
    }

    Stop-ProjectResidents

    $status = @(& git status --porcelain)
    $SavedWip = $false
    if ($status.Count -gt 0) {
        & git checkout -q -b $RescueWipBranch
        if ($LASTEXITCODE -ne 0) {
            throw "could not create $RescueWipBranch"
        }
        $excludesFile = Join-Path $TemporaryBackup "git-local-excludes"
        Set-Content -LiteralPath $excludesFile -Value $GitExcludes -Encoding ASCII
        & git -c "core.excludesFile=$excludesFile" add -A
        if ($LASTEXITCODE -ne 0) {
            throw "could not stage rescue work"
        }
        & git diff --cached --quiet
        if ($LASTEXITCODE -ne 0) {
            & git commit -q -m "chore(rescue): save pre-rollback work [$RunId]" --no-verify
            if ($LASTEXITCODE -ne 0) {
                throw "could not commit rescue work"
            }
            $SavedWip = $true
        }
        Write-Host "Saved uncommitted work at $RescueWipBranch"
    }

    & git checkout -q $WorkBranch
    if ($LASTEXITCODE -ne 0) {
        & git checkout -q -B $WorkBranch
        if ($LASTEXITCODE -ne 0) {
            throw "could not switch to work branch $WorkBranch"
        }
    }
    & git reset --hard $TargetRef
    if ($LASTEXITCODE -ne 0) {
        throw "could not reset to $TargetRef"
    }
    & git clean @CleanArguments | Out-Null
    if ($LASTEXITCODE -ne 0) {
        throw "could not clean untracked files"
    }

    if ((Test-Path -LiteralPath $ProtectedPatch) -and ((Get-Item -LiteralPath $ProtectedPatch).Length -gt 0)) {
        & git apply --binary --whitespace=nowarn $ProtectedPatch
        if ($LASTEXITCODE -ne 0) {
            throw "could not restore tracked changes in protected paths"
        }
    }

    foreach ($relative in $RuntimeFiles) {
        $backup = Join-Path $TemporaryBackup $relative
        if (Test-Path -LiteralPath $backup -PathType Leaf) {
            $destination = Join-Path $ProjectRoot $relative
            $parent = Split-Path -Parent $destination
            New-Item -ItemType Directory -Path $parent -Force | Out-Null
            Copy-Item -LiteralPath $backup -Destination $destination -Force
        }
    }

    Write-Host "Restored $TargetRef ($TargetSha) on branch $WorkBranch"
    Write-Host "Previous state: $RescueHeadBranch"
    if ($SavedWip) {
        Write-Host "Uncommitted rescue state: $RescueWipBranch"
    }
} finally {
    if (Test-Path -LiteralPath $TemporaryBackup) {
        Remove-Item -LiteralPath $TemporaryBackup -Recurse -Force -ErrorAction SilentlyContinue
    }
}

exit 0
