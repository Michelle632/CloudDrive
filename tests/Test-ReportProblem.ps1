Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$repoRoot = Split-Path -Parent $PSScriptRoot
. (Join-Path $repoRoot 'src\models\ConnectionState.ps1')
. (Join-Path $repoRoot 'src\services\IssueReporterService.ps1')

$passed = 0
function Assert-True([bool]$Condition, [string]$Message) {
    if (-not $Condition) {
        throw "ASSERT FAILED: $Message"
    }
    $script:passed++
}

# 1. Redaction test
$raw = @(
    'Bearer super_secret_bearer_token_123456',
    'ndus=mock_terabox_cookie_value_999999',
    'BDUSS=mock_bduss_value_123456',
    'token=my_real_secret_token_abc',
    'Contact alice@example.com from 192.168.1.42:58407',
    'File at C:\Users\Alice\Documents\secret.pdf and /home/alice/notes.txt',
    'Decoy nscd_canary_7f9a2c1e8b4d0f3a6c5e9b2d1a8f4e7c',
    'JWT eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.dozjgNryP4J3jVmNHl0w5N_XgL0n3I9PlFUP0THsR8U'
) -join "`n"

$cleaned = Format-RedactedIssueText -Text $raw -MaxLength 2000
Assert-True ($cleaned -notmatch 'super_secret_bearer_token_123456') 'Bearer token must be redacted'
Assert-True ($cleaned -notmatch 'mock_terabox_cookie_value_999999') 'ndus cookie must be redacted'
Assert-True ($cleaned -notmatch 'mock_bduss_value_123456') 'BDUSS cookie must be redacted'
Assert-True ($cleaned -notmatch 'my_real_secret_token_abc') 'token param must be redacted'
Assert-True ($cleaned -notmatch 'alice@example\.com') 'email must be redacted'
Assert-True ($cleaned -notmatch '192\.168\.1\.42') 'IP address must be redacted'
Assert-True ($cleaned -notmatch 'C:\\Users\\Alice') 'Windows user path must be redacted'
Assert-True ($cleaned -notmatch '/home/alice') 'Linux user path must be redacted'
Assert-True ($cleaned -notmatch 'nscd_canary_7f9a2c1e8b4d0f3a6c5e9b2d1a8f4e7c') 'canary token must be redacted'
Assert-True ($cleaned -notmatch 'eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9') 'JWT must be redacted'

# 2. Diagnostics & URL generation
$diag = Format-DesktopDiagnosticSnapshot `
    -AppVersion '2.2.11' `
    -OsVersion 'Microsoft Windows NT 10.0.26100.0' `
    -PowerShellVersion '5.1' `
    -Theme 'GraphiteMonoDark' `
    -WinFspInstalled $true `
    -RcloneFound $true `
    -CompanionEnabled $true `
    -MountedDriveCount 3 `
    -ConfiguredAccountCount 4 `
    -WorkingSetMb 24

$url = New-GitHubBugReportUrl `
    -Platform 'Windows Desktop' `
    -AppVersion '2.2.11' `
    -Category 'Connection / Pairing' `
    -Summary 'Mobile could not reach PC at 192.168.1.9:58407' `
    -Steps "1. Click Pair Phone`n2. Scan QR" `
    -Diagnostics $diag `
    -IncludeDiagnostics $true

Assert-True ($url.StartsWith('https://github.com/naborajs/CloudDrive/issues/new?')) 'URL must target GitHub issues/new'
Assert-True ($url -match 'template=bug_report\.yml') 'URL must select bug_report.yml template'
Assert-True ($url -match 'platform=Windows%20Desktop') 'URL must encode platform'
Assert-True ($url -match 'version=2\.2\.11') 'URL must include version'
Assert-True ($url -notmatch '192\.168\.1\.9') 'URL must redact IP in summary'
Assert-True ($url.Length -le 6000) 'URL must stay under safe length cap'

# 3. Opt-out diagnostics + heavily percent-encoded truncation cap + PEM/path redaction
$unicodeSummary = (([string][char]0x6E2C) * 1000) + " C:/Users/Alice/file.txt /Users/Alice/doc.md -----BEGIN PRIVATE KEY-----`nabc`n-----END PRIVATE KEY-----"
$longUrl = New-GitHubBugReportUrl `
    -Platform 'Linux Desktop' `
    -AppVersion '2.2.11' `
    -Category 'Other' `
    -Summary $unicodeSummary `
    -Steps (([string][char]0x8A9E) * 1000) `
    -Diagnostics $diag `
    -IncludeDiagnostics $false

Assert-True ($longUrl -notmatch 'diagnostics=') 'URL must omit diagnostics when opted out'
Assert-True ($longUrl -notmatch 'Alice') 'Forward-slash and macOS user paths must be redacted'
Assert-True ($longUrl -notmatch 'PRIVATE%20KEY') 'PEM private key header must be redacted'
Assert-True ($longUrl.Length -le 6000) 'Heavily encoded URL must stay under 6000 chars'

# 4. Standalone dot-source redaction check (without ConnectionState.ps1)
$standaloneOut = powershell.exe -NoProfile -ExecutionPolicy Bypass -Command "Set-StrictMode -Version Latest; . '$repoRoot\src\services\IssueReporterService.ps1'; Format-RedactedIssueText -Text 'token=secret123456 password=pw999 C:/Users/Bob/a.txt'"
Assert-True ($standaloneOut -notmatch 'secret123456') 'Standalone redactor must scrub token='
Assert-True ($standaloneOut -notmatch 'pw999') 'Standalone redactor must scrub password='
Assert-True ($standaloneOut -notmatch 'Bob') 'Standalone redactor must scrub forward-slash user paths'

Write-Host "Test-ReportProblem PASSED ($passed assertions)"
exit 0
