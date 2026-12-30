<#
.SYNOPSIS
    Prints a live, truthful NS Cloud Drive downloads & active-user report.

.DESCRIPTION
    Fetches aggregate metrics from https://api.naborajs.me/functions/v1/clouddrive-stats.
    With -Detailed and VPS SSH access, also prints per-version, per-platform,
    excluded-burst, daily-rollup, and per-release binary download breakdowns directly
    from clouddrive.get_detailed_report() on the VPS (zero PII, zero raw hashes).

.PARAMETER StatsUrl
    Public aggregate stats endpoint URL.

.PARAMETER Detailed
    Fetch extended breakdown via SSH to the VPS Postgres container.

.PARAMETER SshHost
    SSH host alias used with -Detailed (default: VPS).
#>
[CmdletBinding()]
param(
    [string]$StatsUrl = 'https://api.naborajs.me/functions/v1/clouddrive-stats',
    [switch]$Detailed,
    [string]$SshHost = 'VPS'
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

Write-Host '=== NS Cloud Drive - Live Telemetry & Downloads Report ===' -ForegroundColor Cyan

$s = Invoke-RestMethod -Uri $StatsUrl -TimeoutSec 10
Write-Host ("Generated (downloads snapshot): {0}" -f $(if ($s.downloads_updated_at) { $s.downloads_updated_at } else { 'n/a' })) -ForegroundColor DarkGray
Write-Host ''

Write-Host '--- Release Downloads (GitHub Releases) ---' -ForegroundColor Yellow
Write-Host ("  Binary downloads (excl. checksums) : {0}" -f $s.binary_downloads_total) -ForegroundColor Green
Write-Host ("    Windows .zip                     : {0}" -f $s.downloads_breakdown.win_zip)
Write-Host ("    Windows .exe                     : {0}" -f $s.downloads_breakdown.win_exe)
Write-Host ("    Linux .tar.gz                    : {0}" -f $s.downloads_breakdown.linux_tar)
Write-Host ("    Android .apk                     : {0}" -f $s.downloads_breakdown.android_apk)
Write-Host ("  Checksum sidecars (.sha256)        : {0}" -f $s.downloads_breakdown.checksum) -ForegroundColor DarkGray
Write-Host ("  Raw GitHub asset total             : {0}" -f $s.raw_downloads_total) -ForegroundColor DarkGray
Write-Host ''

Write-Host '--- Opt-Out Anonymous Installs (Zero PII) ---' -ForegroundColor Yellow
Write-Host ("  Clean active installs              : {0}" -f $s.total_installs) -ForegroundColor Green
Write-Host ("  Returning users (2+ distinct days) : {0}" -f $s.returning_installs) -ForegroundColor Green
Write-Host ("  Loyal users (3+ distinct days)     : {0}" -f $s.loyal_installs)
Write-Host ("  Active 24h / 7d / 30d              : {0} / {1} / {2}" -f $s.dau_clean, $s.active_7d, $s.active_30d)
Write-Host ("  Quarantined burst/test rows        : {0} (raw total: {1})" -f $s.excluded_installs, $s.raw_installs) -ForegroundColor DarkGray
Write-Host ''

Write-Host '--- Clean Platform Breakdown ---' -ForegroundColor Yellow
Write-Host ("  Windows : {0}" -f $s.windows_installs)
Write-Host ("  Linux   : {0}" -f $s.linux_installs)
Write-Host ("  Android : {0}" -f $s.android_installs)
Write-Host ("  iOS     : {0}" -f $s.ios_installs)
Write-Host ("  Unknown : {0}" -f $s.unknown_installs)

if ($Detailed) {
    Write-Host ''
    Write-Host '--- Detailed VPS Breakdown (via SSH) ---' -ForegroundColor Yellow
    $sql = 'SELECT clouddrive.get_detailed_report()::text;'
    $jsonRaw = & ssh $SshHost "docker exec supabase-db psql -t -A -U postgres -d postgres -c '$sql'"
    if ($LASTEXITCODE -ne 0 -or [string]::IsNullOrWhiteSpace($jsonRaw)) {
        throw "Failed to fetch detailed report via SSH host '$SshHost'."
    }
    $rep = ($jsonRaw -join "`n") | ConvertFrom-Json

    Write-Host ''
    Write-Host '  Version Rollout (clean installs):' -ForegroundColor Cyan
    foreach ($v in @($rep.versions)) {
        Write-Host ("    {0,-8} {1,-10} total={2,3}  returning={3,3}" -f $v.platform, $v.app_version, $v.cnt, $v.returning_cnt)
    }

    Write-Host ''
    Write-Host '  Quarantined Reasons:' -ForegroundColor Cyan
    foreach ($e in @($rep.excluded_reasons)) {
        Write-Host ("    {0,-32} count={1}" -f $e.reason, $e.cnt)
    }

    Write-Host ''
    Write-Host '  Recent Daily Rollups (UTC):' -ForegroundColor Cyan
    foreach ($d in @($rep.daily_series)) {
        $dlStr = if ($null -ne $d.binary_downloads_total) { "$($d.binary_downloads_total)" } else { '-' }
        $deltaStr = if ($null -ne $d.binary_downloads_delta) { "+$($d.binary_downloads_delta)" } else { '-' }
        Write-Host ("    {0}  dau={1,2}  ret={2,2}  new={3,2}  burst={4,2}  dl={5} ({6})" -f $d.day_utc, $d.dau_clean, $d.dau_returning, $d.new_installs_clean, $d.excluded_burst_rows, $dlStr, $deltaStr)
    }

    Write-Host ''
    Write-Host '  Top Releases (binary downloads, excl. .sha256):' -ForegroundColor Cyan
    foreach ($r in (@($rep.latest_releases) | Select-Object -First 10)) {
        Write-Host ("    {0,-8} binary={1,3} (zip={2,3} exe={3,3} linux={4,2} apk={5,2}) checksum={6,2}" -f $r.tag_name, $r.binary_dl, $r.win_zip, $r.win_exe, $r.linux_tar, $r.android_apk, $r.checksum_dl)
    }
}
