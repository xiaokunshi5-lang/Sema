Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$env:PYTHONUTF8 = "1"

$PackageRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
$MetadataPath = Join-Path $PackageRoot "BUILD-METADATA.json"
$ChecksumPath = Join-Path $PackageRoot "SHA256SUMS.txt"
$Results = New-Object System.Collections.Generic.List[object]
$Overall = "PASS"
$ExitCode = 0
$WorkRoot = ""
$metadata = $null
$Architecture = ""

function Add-Case {
    param(
        [string]$Id,
        [string]$Title,
        [string]$Status,
        [string]$Details
    )
    $script:Results.Add([pscustomobject]@{
        id = $Id
        title = $Title
        status = $Status
        details = $Details
    }) | Out-Null
    if ($Status -eq "FAIL") {
        $script:Overall = "FAIL"
    } elseif ($Status -eq "BLOCKED" -and $script:Overall -ne "FAIL") {
        $script:Overall = "BLOCKED"
    }
}

function Invoke-External {
    param(
        [string]$FilePath,
        [string[]]$Arguments,
        [string]$WorkingDirectory
    )
    Push-Location -LiteralPath $WorkingDirectory
    try {
        $output = (& $FilePath @Arguments 2>&1 | Out-String)
        $code = $LASTEXITCODE
    } finally {
        Pop-Location
    }
    return [pscustomobject]@{
        exit_code = $code
        output = $output
    }
}

function Invoke-Git {
    param([string]$WorkingDirectory, [string[]]$Arguments)
    $result = Invoke-External -FilePath "git" -Arguments $Arguments -WorkingDirectory $WorkingDirectory
    if ($result.exit_code -ne 0) {
        throw "git command failed: $($Arguments -join ' ')"
    }
    return $result.output
}

function Assert-Condition {
    param([bool]$Condition, [string]$Message)
    if (-not $Condition) {
        throw $Message
    }
}

function Test-Checksums {
    $root = (Resolve-Path -LiteralPath $PackageRoot).Path
    $listed = @{}
    foreach ($line in Get-Content -LiteralPath $ChecksumPath -Encoding UTF8) {
        if ([string]::IsNullOrWhiteSpace($line)) {
            continue
        }
        $match = [regex]::Match($line, '^([0-9a-fA-F]{64}) \*(.+)$')
        Assert-Condition $match.Success "invalid SHA256SUMS.txt line"
        $relative = $match.Groups[2].Value
        if ([System.IO.Path]::IsPathRooted($relative) -or $relative.Contains("..")) {
            throw "unsafe checksum path"
        }
        $normalized = $relative.Replace("\", "/")
        $listed[$normalized] = $true
        $path = (Resolve-Path -LiteralPath (Join-Path $root $relative)).Path
        if (-not $path.StartsWith($root, [System.StringComparison]::OrdinalIgnoreCase)) {
            throw "checksum path escaped the package"
        }
        $actual = (Get-FileHash -LiteralPath $path -Algorithm SHA256).Hash.ToLowerInvariant()
        if ($actual -ne $match.Groups[1].Value.ToLowerInvariant()) {
            throw "artifact hash mismatch"
        }
    }
    foreach ($file in Get-ChildItem -LiteralPath $root -Recurse -File) {
        $relative = $file.FullName.Substring($root.Length).TrimStart("\", "/").Replace("\", "/")
        if ($relative -eq "SHA256SUMS.txt") {
            continue
        }
        Assert-Condition $listed.ContainsKey($relative) "unlisted package file: $relative"
    }
}

function Test-LineEndings {
    foreach ($path in @(
        (Join-Path $PackageRoot "validate-stage.cmd"),
        (Join-Path $PackageRoot "validate-stage.ps1"),
        (Join-Path $PackageRoot "files\rollback.bat"),
        (Join-Path $PackageRoot "files\rollback.ps1")
    )) {
        $bytes = [System.IO.File]::ReadAllBytes($path)
        if ($bytes.Length -ge 3 -and $bytes[0] -eq 0xEF -and $bytes[1] -eq 0xBB -and $bytes[2] -eq 0xBF) {
            throw "UTF-8 BOM found"
        }
        $text = [System.Text.Encoding]::UTF8.GetString($bytes)
        if (-not $text.Contains("`r`n") -or $text -match "(?<!`r)`n") {
            throw "non-CRLF line ending found"
        }
    }
}

function Test-RetiredCommand {
    $needle = "w" + "mic"
    foreach ($path in @(
        (Join-Path $PackageRoot "files\rollback.bat"),
        (Join-Path $PackageRoot "files\rollback.ps1")
    )) {
        $text = (Get-Content -LiteralPath $path -Raw).ToLowerInvariant()
        if ($text.Contains($needle)) {
            throw "retired process command found"
        }
    }
}

function Find-Python312 {
    $py = Get-Command py -ErrorAction SilentlyContinue
    if ($null -ne $py) {
        $probe = Invoke-External -FilePath $py.Source -Arguments @("-3.12", "-c", "import sys; print(sys.version_info[:2])") -WorkingDirectory $PackageRoot
        if ($probe.exit_code -eq 0 -and $probe.output.Contains("(3, 12)")) {
            return @{ launcher = $py.Source; prefix = @("-3.12") }
        }
    }
    $python = Get-Command python -ErrorAction SilentlyContinue
    if ($null -ne $python) {
        $probe = Invoke-External -FilePath $python.Source -Arguments @("-c", "import sys; print(sys.version_info[:2])") -WorkingDirectory $PackageRoot
        if ($probe.exit_code -eq 0 -and $probe.output.Contains("(3, 12)")) {
            return @{ launcher = $python.Source; prefix = @() }
        }
    }
    return $null
}

function Get-HostArchitecture {
    $value = $env:PROCESSOR_ARCHITECTURE
    if ([string]::IsNullOrWhiteSpace($value)) {
        $value = $env:PROCESSOR_ARCHITEW6432
    }
    if (-not [string]::IsNullOrWhiteSpace($value)) {
        return $value.ToUpperInvariant()
    }
    $processor = Get-CimInstance Win32_Processor -ErrorAction Stop | Select-Object -First 1
    switch ([int]$processor.Architecture) {
        0 { return "X86" }
        9 { return "AMD64" }
        12 { return "ARM64" }
        default { return "UNKNOWN" }
    }
}

function Initialize-TestRepo {
    $root = Join-Path $WorkRoot "repo"
    New-Item -ItemType Directory -Path $root -Force | Out-Null
    Invoke-Git -WorkingDirectory $root -Arguments @("init", "-q") | Out-Null
    Invoke-Git -WorkingDirectory $root -Arguments @("config", "user.name", "Stage Validation") | Out-Null
    Invoke-Git -WorkingDirectory $root -Arguments @("config", "user.email", "stage-validation@local") | Out-Null
    $scripts = Join-Path $root "scripts"
    New-Item -ItemType Directory -Path $scripts -Force | Out-Null
    Copy-Item -LiteralPath (Join-Path $PackageRoot "files\rollback.ps1") -Destination (Join-Path $scripts "rollback.ps1")
    Copy-Item -LiteralPath (Join-Path $PackageRoot "files\rollback.bat") -Destination (Join-Path $scripts "rollback.bat")
    $tracked = [ordered]@{
        ".agents\tracked.txt" = "agent-c1"
        "scripts\tracked.txt" = "script-c1"
        "glossary_bank\tracked.json" = "{`"version`":1}"
        "tracked.txt" = "C1"
    }
    foreach ($relative in $tracked.Keys) {
        $path = Join-Path $root $relative
        New-Item -ItemType Directory -Path (Split-Path -Parent $path) -Force | Out-Null
        Set-Content -LiteralPath $path -Value $tracked[$relative] -Encoding UTF8
    }
    Invoke-Git -WorkingDirectory $root -Arguments @("add", ".") | Out-Null
    Invoke-Git -WorkingDirectory $root -Arguments @("commit", "-q", "-m", "C1") | Out-Null
    Invoke-Git -WorkingDirectory $root -Arguments @("tag", "c1") | Out-Null
    Set-Content -LiteralPath (Join-Path $root "tracked.txt") -Value "C2" -Encoding ASCII
    Invoke-Git -WorkingDirectory $root -Arguments @("add", "tracked.txt") | Out-Null
    Invoke-Git -WorkingDirectory $root -Arguments @("commit", "-q", "-m", "C2") | Out-Null
    Invoke-Git -WorkingDirectory $root -Arguments @("tag", "c2") | Out-Null
    return $root
}

function Add-ProtectedAssets {
    param([string]$Repo)
    $assets = [ordered]@{
        ".env" = "VALIDATION_ONLY=keep"
        ".venv-v2\keep.txt" = "venv-v2"
        "node_modules\keep.js" = "node"
        "src-tauri\target\keep.bin" = "target"
        "config\user_settings.json" = "{}"
        "config\glossary.json" = "{}"
        "glossary_bank\custom.json" = "{}"
        "exports\note.md" = "note"
        "logs\runtime.log" = "log"
    }
    foreach ($relative in $assets.Keys) {
        $path = Join-Path $Repo $relative
        New-Item -ItemType Directory -Path (Split-Path -Parent $path) -Force | Out-Null
        Set-Content -LiteralPath $path -Value $assets[$relative] -Encoding UTF8
    }
    $trackedChanges = [ordered]@{
        ".agents\tracked.txt" = "agent-dirty"
        "scripts\tracked.txt" = "script-dirty"
        "glossary_bank\tracked.json" = "{`"version`":2}"
    }
    foreach ($relative in $trackedChanges.Keys) {
        Set-Content -LiteralPath (Join-Path $Repo $relative) -Value $trackedChanges[$relative] -Encoding UTF8
    }
    Set-Content -LiteralPath (Join-Path $Repo "scratch.txt") -Value "remove" -Encoding ASCII
}

function Assert-ProtectedAssets {
    param([string]$Repo)
    $expected = @{
        ".env" = "VALIDATION_ONLY=keep"
        ".venv-v2\keep.txt" = "venv-v2"
        "node_modules\keep.js" = "node"
        "src-tauri\target\keep.bin" = "target"
        "config\user_settings.json" = "{}"
        "config\glossary.json" = "{}"
        "glossary_bank\custom.json" = "{}"
        "exports\note.md" = "note"
        "logs\runtime.log" = "log"
        ".agents\tracked.txt" = "agent-dirty"
        "scripts\tracked.txt" = "script-dirty"
        "glossary_bank\tracked.json" = "{`"version`":2}"
    }
    foreach ($relative in $expected.Keys) {
        $path = Join-Path $Repo $relative
        Assert-Condition (Test-Path -LiteralPath $path -PathType Leaf) "protected asset missing"
        $value = (Get-Content -LiteralPath $path -Raw).Trim()
        Assert-Condition ($value -eq $expected[$relative]) "protected asset changed"
    }
    Assert-Condition (-not (Test-Path -LiteralPath (Join-Path $Repo "scratch.txt"))) "scratch file was not cleaned"
}

function ConvertTo-MarkdownCell {
    param([string]$Value)
    return ($Value -replace '\|', '/').Replace("`r", " ").Replace("`n", " ")
}

try {
    Assert-Condition ([Environment]::OSVersion.Platform -eq [PlatformID]::Win32NT) "validation must run on Windows"
    $Architecture = Get-HostArchitecture
    Assert-Condition ($Architecture -eq "AMD64") "validation requires Windows x64 (AMD64); found $Architecture"
    Assert-Condition (Test-Path -LiteralPath $MetadataPath -PathType Leaf) "missing BUILD-METADATA.json"
    Assert-Condition (Test-Path -LiteralPath $ChecksumPath -PathType Leaf) "missing SHA256SUMS.txt"
    $metadata = Get-Content -LiteralPath $MetadataPath -Raw | ConvertFrom-Json
    Assert-Condition ($metadata.stage -eq 1) "unexpected stage"
    Assert-Condition ([string]$metadata.source_commit -match '^[0-9a-f]{40}$') "invalid source commit"
    Add-Case "S1-WIN-01" "Windows x64 and metadata" "PASS" "Windows AMD64 host; source $($metadata.source_commit.Substring(0, 12)); stage $($metadata.stage)"

    Test-Checksums
    Add-Case "S1-WIN-02" "Artifact integrity" "PASS" "All SHA256SUMS entries match"

    Test-LineEndings
    Add-Case "S1-WIN-03" "Windows line endings" "PASS" "CMD and PS1 are CRLF without BOM"

    Test-RetiredCommand
    Add-Case "S1-WIN-04" "Retired process command" "PASS" "No retired process command in rollback scripts"

    $WorkRoot = Join-Path ([System.IO.Path]::GetTempPath()) ("sema-stage1-" + [Guid]::NewGuid().ToString("N"))
    New-Item -ItemType Directory -Path $WorkRoot -Force | Out-Null
    $repo = Initialize-TestRepo

    $usage = Invoke-External -FilePath $env:ComSpec -Arguments @("/d", "/c", "scripts\rollback.bat") -WorkingDirectory $repo
    Assert-Condition ($usage.exit_code -eq 1) "CMD without a target must fail"
    Add-Case "S1-WIN-05" "CMD requires explicit target" "PASS" "Exit 1 and usage output"

    $listed = Invoke-External -FilePath $env:ComSpec -Arguments @("/d", "/c", "scripts\rollback.bat --list") -WorkingDirectory $repo
    Assert-Condition ($listed.exit_code -eq 0) "CMD list failed"
    Assert-Condition ($listed.output.Contains("c1") -and $listed.output.Contains("c2")) "CMD list omitted tags"
    Add-Case "S1-WIN-06" "CMD list tags" "PASS" "c1 and c2 tags are readable"

    $before = (Invoke-Git -WorkingDirectory $repo -Arguments @("rev-parse", "HEAD")).Trim()
    Add-ProtectedAssets $repo
    $dryRun = Invoke-External -FilePath (Join-Path $PackageRoot "files\rollback.ps1") -Arguments @("c1", "--dry-run") -WorkingDirectory $repo
    Assert-Condition ($dryRun.exit_code -eq 0) "PowerShell dry-run failed"
    $after = (Invoke-Git -WorkingDirectory $repo -Arguments @("rev-parse", "HEAD")).Trim()
    Assert-Condition ($before -eq $after) "dry-run changed HEAD"
    Assert-Condition (Test-Path -LiteralPath (Join-Path $repo "scratch.txt")) "dry-run deleted scratch file"
    $dryRunBranches = Invoke-Git -WorkingDirectory $repo -Arguments @("branch", "--list", "rescue/*")
    Assert-Condition ([string]::IsNullOrWhiteSpace($dryRunBranches)) "dry-run created rescue branches"
    Add-Case "S1-WIN-07" "PowerShell dry-run" "PASS" "HEAD, worktree and rescue branches unchanged"

    $rollback = Invoke-External -FilePath (Join-Path $PackageRoot "files\rollback.ps1") -Arguments @("c1") -WorkingDirectory $repo
    Assert-Condition ($rollback.exit_code -eq 0) "PowerShell rollback failed"
    $rolledBack = (Invoke-Git -WorkingDirectory $repo -Arguments @("rev-parse", "HEAD")).Trim()
    $target = (Invoke-Git -WorkingDirectory $repo -Arguments @("rev-parse", "c1")).Trim()
    Assert-Condition ($rolledBack -eq $target) "rollback did not reach c1"
    Assert-ProtectedAssets $repo
    $branches = Invoke-Git -WorkingDirectory $repo -Arguments @("branch", "--list", "rescue/*")
    Assert-Condition ($branches.Contains("rescue/head_")) "rescue/head branch missing"
    Assert-Condition ($branches.Contains("rescue/wip_")) "rescue/wip branch missing"
    Add-Case "S1-WIN-08" "Lossless rollback" "PASS" "c1 restored; tracked and untracked protected changes intact; rescue branches created"

    $python = Find-Python312
    if ($null -eq $python) {
        Add-Case "S1-WIN-09" "Cross-platform watchdog" "BLOCKED" "Python 3.12 launcher unavailable"
    } else {
        $watchdog = Join-Path $PackageRoot "files\watchdog_gate.py"
        $arguments = @($python.prefix) + @($watchdog, "--self-test")
        $watchdogResult = Invoke-External -FilePath $python.launcher -Arguments $arguments -WorkingDirectory $PackageRoot
        Assert-Condition ($watchdogResult.exit_code -eq 0) "watchdog self-test failed"
        Assert-Condition ($watchdogResult.output.Contains("WATCHDOG SELF-TEST PASS")) "watchdog did not report PASS"
        Add-Case "S1-WIN-09" "Cross-platform watchdog" "PASS" "Windows command adaptation and self-test passed"
    }
} catch {
    $message = ConvertTo-MarkdownCell ([string]$_.Exception.Message)
    Add-Case "S1-FAIL" "Validation stopped" "FAIL" $message
} finally {
    $ReportRoot = Join-Path ([System.IO.Path]::GetTempPath()) ("sema-stage1-report-" + [Guid]::NewGuid().ToString("N"))
    New-Item -ItemType Directory -Path $ReportRoot -Force | Out-Null
    $reportLines = New-Object System.Collections.Generic.List[string]
    $reportLines.Add("# Windows Stage 1 Validation Report")
    $reportLines.Add("")
    $reportLines.Add("Result: $Overall")
    $reportLines.Add("")
    $reportLines.Add("## Environment")
    $reportLines.Add("")
    $reportLines.Add("- OS: $([Environment]::OSVersion.VersionString)")
    $reportLines.Add("- Architecture: $Architecture")
    $reportLines.Add("- PowerShell: $($PSVersionTable.PSVersion)")
    if ($null -eq $metadata) {
        $reportLines.Add("- Source commit: unavailable")
    } else {
        $reportLines.Add("- Source commit: $($metadata.source_commit)")
    }
    $reportLines.Add("")
    $reportLines.Add("## Cases")
    $reportLines.Add("")
    $reportLines.Add("| CASE | Check | Status | Details |")
    $reportLines.Add("| :--- | :--- | :--- | :--- |")
    foreach ($result in $Results) {
        $reportLines.Add("| $($result.id) | $(ConvertTo-MarkdownCell $result.title) | $($result.status) | $(ConvertTo-MarkdownCell $result.details) |")
    }
    $reportLines.Add("")
    $reportLines.Add("## Privacy")
    $reportLines.Add("")
    $reportLines.Add("This report contains no credentials, API keys, private hostnames or user-state files.")
    Set-Content -LiteralPath (Join-Path $ReportRoot "validation-report.md") -Value $reportLines -Encoding UTF8
    $reportCommit = ""
    if ($null -ne $metadata) {
        $reportCommit = [string]$metadata.source_commit
    }
    $environment = [ordered]@{
        result = $Overall
        os = [Environment]::OSVersion.VersionString
        architecture = $Architecture
        powershell = [string]$PSVersionTable.PSVersion
        source_commit = $reportCommit
    }
    [ordered]@{
        environment = $environment
        cases = $Results
    } | ConvertTo-Json -Depth 6 | Set-Content -LiteralPath (Join-Path $ReportRoot "validation-results.json") -Encoding UTF8
    $reportZip = Join-Path ([System.IO.Path]::GetTempPath()) ("validation-report-" + [Guid]::NewGuid().ToString("N") + ".zip")
    Compress-Archive -Path (Join-Path $ReportRoot "*") -DestinationPath $reportZip -CompressionLevel Optimal
    $reportHash = (Get-FileHash -LiteralPath $reportZip -Algorithm SHA256).Hash.ToLowerInvariant()
    if ($Overall -eq "PASS") {
        $ExitCode = 0
    } elseif ($Overall -eq "BLOCKED") {
        $ExitCode = 3
    } else {
        $ExitCode = 2
    }
    Write-Host "STAGE1 VALIDATION: $Overall"
    Write-Host "REPORT ZIP: $reportZip"
    Write-Host "REPORT SHA256: $reportHash"
    if (-not [string]::IsNullOrWhiteSpace($WorkRoot) -and (Test-Path -LiteralPath $WorkRoot)) {
        Remove-Item -LiteralPath $WorkRoot -Recurse -Force -ErrorAction SilentlyContinue
    }
    Remove-Item -LiteralPath $ReportRoot -Recurse -Force -ErrorAction SilentlyContinue
}

exit $ExitCode
