Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

# Builds redacted, pre-filled GitHub Issue URLs targeting .github/ISSUE_TEMPLATE/bug_report.yml.
# Zero secrets, tokens, cookies, emails, IPs, or private user paths ever leave the device.

$script:GitHubIssuesNewUrl = 'https://github.com/naborajs/CloudDrive/issues/new'
$script:BugReportTemplateName = 'bug_report.yml'
$script:MaxIssueUrlLength = 6000

$script:BugReportCategories = @(
    'Connection / Pairing',
    'Upload / Download / Transfers',
    'Drive Mount / Explorer / Files',
    'Cloud Provider (GDrive / TeraBox / VPS / Proton / MEGA / S3)',
    'UI / Theme / Animation',
    'Updater / Installer',
    'Cache / Performance / RAM',
    'Other'
)

function Get-BugReportCategories {
    return @($script:BugReportCategories)
}

function Format-RedactedIssueText {
    [CmdletBinding()]
    param(
        [AllowEmptyString()]
        [string]$Text = '',
        [int]$MaxLength = 1200
    )

    if ([string]::IsNullOrEmpty($Text)) { return '' }

    $preCleaned = $Text -replace '(?is)-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----.*?-----END [A-Z0-9 ]*PRIVATE KEY-----', '[REDACTED_PRIVATE_KEY]'
    $preCleaned = $preCleaned -replace '(?i)-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----', '[REDACTED_PRIVATE_KEY]'
    $lines = $preCleaned -split "\r?\n"
    $cleanedLines = New-Object System.Collections.Generic.List[string]
    foreach ($line in $lines) {
        $s = $line
        if (Get-Command 'Format-SanitizedDiagnosticMessage' -ErrorAction SilentlyContinue) {
            $s = Format-SanitizedDiagnosticMessage $s
        }
        # Inline fallback redactors so standalone calls never leak credentials.
        $s = $s -replace '(?i)("?(?:access_token[s]?|refresh_token|client_secret|jsToken|js_token|token|code|ndus|BDUSS|password|secret)"?\s*:\s*")([^"\\]|\\.)*(")', '$1[REDACTED]$3'
        $s = $s -replace '(?i)(\b(?:access_token[s]?|refresh_token|client_secret|jsToken|js_token|token|code|ndus|BDUSS|password|secret)\s*[=:]\s*["'']?)[^\s&"'';]+(["'']?)', '$1[REDACTED]$2'
        $s = $s -replace '(?i)((?:set-)?cookie\s*:\s*)[^\r\n]+', '$1[REDACTED]'
        $s = $s -replace '(?i)(authorization\s*:\s*(?:Bearer|Basic)\s+)[^\r\n]+', '$1[REDACTED]'
        $s = $s -replace '(?i)Bearer\s+[A-Za-z0-9._~+/=-]+', 'Bearer [REDACTED]'
        $s = $s -replace 'nscd_(?:dev|canary)_[A-Za-z0-9_-]+', '[REDACTED_TOKEN]'
        $s = $s -replace 'NSCD_HONEY_API_[A-Za-z0-9_-]+', '[REDACTED_KEY]'
        $s = $s -replace '\bya29\.[A-Za-z0-9_.\-]+', 'ya29.[REDACTED]'
        $s = $s -replace '\b1//[A-Za-z0-9_.\-]+', '1//[REDACTED]'
        $s = $s -replace '\beyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{6,}', '[REDACTED_JWT]'
        $s = $s -replace '\b(?:ghp|gho|ghu|ghs)_[A-Za-z0-9]{16,}', '[REDACTED_GH_TOKEN]'
        $s = $s -replace '\bgithub_pat_[A-Za-z0-9_]{16,}', '[REDACTED_GH_TOKEN]'
        $s = $s -replace '\bAIza[0-9A-Za-z_\-]{25,}', '[REDACTED_API_KEY]'
        $s = $s -replace '\bsk-[A-Za-z0-9_\-]{16,}', '[REDACTED_KEY]'
        $s = $s -replace '(?i)\b(?:ndus|BDUSS)=[^\s;&"'']+', '[REDACTED_COOKIE]'
        $s = $s -replace '[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}', '[REDACTED_EMAIL]'
        $s = $s -replace '\b(?:\d{1,3}\.){3}\d{1,3}(?::\d{1,5})?\b', '[REDACTED_IP]'
        $s = $s -replace '(?i)[A-Za-z]:[\\/]Users[\\/][^\\/\s]+', '[USER_PATH]'
        $s = $s -replace '/(?:home|Users)/[^/\s]+', '[USER_PATH]'
        $cleanedLines.Add($s)
    }

    $result = ($cleanedLines.ToArray() -join "`n").Trim()
    if ($MaxLength -gt 0 -and $result.Length -gt $MaxLength) {
        $take = [Math]::Max(0, $MaxLength - 3)
        return ($result.Substring(0, $take).TrimEnd() + '...')
    }
    return $result
}

function Format-DesktopDiagnosticSnapshot {
    [CmdletBinding()]
    param(
        [string]$AppVersion = 'unknown',
        [string]$OsVersion = '',
        [string]$PowerShellVersion = '',
        [string]$Theme = '',
        [bool]$WinFspInstalled = $false,
        [bool]$RcloneFound = $false,
        [bool]$CompanionEnabled = $false,
        [int]$MountedDriveCount = 0,
        [int]$ConfiguredAccountCount = 0,
        [int]$WorkingSetMb = 0
    )

    if ([string]::IsNullOrWhiteSpace($OsVersion)) {
        $OsVersion = [System.Environment]::OSVersion.VersionString
    }
    if ([string]::IsNullOrWhiteSpace($PowerShellVersion)) {
        $PowerShellVersion = [string]$PSVersionTable.PSVersion
    }

    $safeVer = Format-RedactedIssueText -Text $AppVersion -MaxLength 40
    $safeOs = Format-RedactedIssueText -Text $OsVersion -MaxLength 80
    $safePs = Format-RedactedIssueText -Text $PowerShellVersion -MaxLength 40
    $safeTheme = Format-RedactedIssueText -Text $Theme -MaxLength 40

    $lines = @(
        "App Version: $safeVer",
        "OS: $safeOs",
        "PowerShell: $safePs",
        "Theme: $safeTheme",
        "WinFsp Installed: $(if ($WinFspInstalled) { 'yes' } else { 'no' })",
        "rclone Found: $(if ($RcloneFound) { 'yes' } else { 'no' })",
        "Companion Enabled: $(if ($CompanionEnabled) { 'yes' } else { 'no' })",
        "Mounted Drives: $([Math]::Max(0, $MountedDriveCount))",
        "Configured Accounts: $([Math]::Max(0, $ConfiguredAccountCount))",
        "Working Set MB: $([Math]::Max(0, $WorkingSetMb))"
    )
    return (Format-RedactedIssueText -Text ($lines -join "`n") -MaxLength 1000)
}

function New-GitHubBugReportUrl {
    [CmdletBinding()]
    param(
        [ValidateSet('Windows Desktop', 'Linux Desktop', 'Android Mobile', 'Mobile Web / PWA')]
        [string]$Platform = 'Windows Desktop',
        [string]$AppVersion = 'unknown',
        [string]$Category = 'Other',
        [string]$Title = '',
        [Parameter(Mandatory = $true)]
        [string]$Summary,
        [string]$Steps = '',
        [string]$Diagnostics = '',
        [bool]$IncludeDiagnostics = $true
    )

    $firstLine = ($Summary.Trim() -split "\r?\n")[0]
    $rawTitle = if (-not [string]::IsNullOrWhiteSpace($Title)) { $Title.Trim() } else { $firstLine }
    $rawTitle = $rawTitle -replace '(?i)^\[BUG\]\s*', ''
    $cleanTitle = Format-RedactedIssueText -Text $rawTitle -MaxLength 90
    if ([string]::IsNullOrWhiteSpace($cleanTitle)) { $cleanTitle = 'Issue report' }
    $finalTitle = "[BUG] $cleanTitle"

    $cleanVersion = Format-RedactedIssueText -Text $AppVersion -MaxLength 40
    if ([string]::IsNullOrWhiteSpace($cleanVersion)) { $cleanVersion = 'unknown' }
    $cleanSummary = Format-RedactedIssueText -Text $Summary -MaxLength 1200
    $cleanSteps = Format-RedactedIssueText -Text $Steps -MaxLength 900
    $cleanDiag = if ($IncludeDiagnostics -and -not [string]::IsNullOrWhiteSpace($Diagnostics)) {
        Format-RedactedIssueText -Text $Diagnostics -MaxLength 1000
    } else {
        ''
    }

    $buildUrl = {
        param([string]$S, [string]$St, [string]$D)
        $pairs = New-Object System.Collections.Generic.List[string]
        $ordered = [ordered]@{
            template = $script:BugReportTemplateName
            title = $finalTitle
            platform = $Platform
            version = $cleanVersion
            category = $Category
            summary = $S
            steps = $St
            diagnostics = $D
        }
        foreach ($key in $ordered.Keys) {
            $val = [string]$ordered[$key]
            if (-not [string]::IsNullOrEmpty($val)) {
                $pairs.Add(([Uri]::EscapeDataString($key) + '=' + [Uri]::EscapeDataString($val)))
            }
        }
        return ($script:GitHubIssuesNewUrl + '?' + ($pairs.ToArray() -join '&'))
    }

    $url = & $buildUrl $cleanSummary $cleanSteps $cleanDiag
    $guard = 0
    while ($url.Length -gt $script:MaxIssueUrlLength -and $guard -lt 24) {
        $guard++
        if ($cleanDiag.Length -gt 0) {
            if ($cleanDiag.Length -le 80) { $cleanDiag = '' }
            else { $cleanDiag = $cleanDiag.Substring(0, [int]($cleanDiag.Length / 2)).TrimEnd() + '...' }
        } elseif ($cleanSteps.Length -gt 0) {
            if ($cleanSteps.Length -le 60) { $cleanSteps = '' }
            else { $cleanSteps = $cleanSteps.Substring(0, [int]($cleanSteps.Length / 2)).TrimEnd() + '...' }
        } elseif ($cleanSummary.Length -gt 40) {
            $take = [Math]::Max(20, [int]($cleanSummary.Length / 2))
            $cleanSummary = $cleanSummary.Substring(0, $take).TrimEnd() + '...'
        } else {
            break
        }
        $url = & $buildUrl $cleanSummary $cleanSteps $cleanDiag
    }
    return $url
}
