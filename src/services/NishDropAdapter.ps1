#Requires -Version 5.1
<#
.SYNOPSIS
    Thin black-box adapter for the external NishDrop P2P sidecar (`nishdrop serve`).
.DESCRIPTION
    Zero NishDrop source code is copied or vendored into NS Cloud Drive.
    Spawns `nishdrop serve` strictly on demand (0 MB idle RAM) and exchanges
    newline-delimited JSON-RPC commands/events over stdio.
    All code in this module is 7-bit ASCII and StrictMode-safe.
#>

Set-StrictMode -Version Latest

$script:NishDropAppId = 'ns-clouddrive'

function ConvertTo-NishDropRouteBadge {
    [CmdletBinding()]
    param(
        [string]$RawRoute = ''
    )
    $clean = [string]$RawRoute
    if ([string]::IsNullOrWhiteSpace($clean)) { return '' }
    switch ($clean.Trim()) {
        'LAN Direct' { return 'LAN' }
        'Direct P2P' { return 'P2P Direct' }
        'TURN Relay' { return 'Relay' }
    }
    $low = $clean.ToLowerInvariant()
    if ($low -like '*lan*') { return 'LAN' }
    if ($low -like '*relay*' -or $low -like '*turn*') { return 'Relay' }
    return 'P2P Direct'
}

function Resolve-NishDropBinary {
    [CmdletBinding()]
    param(
        [string]$OverridePath = ''
    )
    $candidates = New-Object 'System.Collections.Generic.List[string]'
    if (-not [string]::IsNullOrWhiteSpace($OverridePath)) {
        [void]$candidates.Add($OverridePath.Trim())
    }
    if (-not [string]::IsNullOrWhiteSpace([string]$env:NSCD_NISHDROP_BIN)) {
        [void]$candidates.Add(([string]$env:NSCD_NISHDROP_BIN).Trim())
    }
    $cmd = Get-Command -Name 'nishdrop' -ErrorAction SilentlyContinue
    if ($cmd -and -not [string]::IsNullOrWhiteSpace([string]$cmd.Source)) {
        [void]$candidates.Add([string]$cmd.Source)
    }
    $homeDir = [Environment]::GetFolderPath('UserProfile')
    if (-not [string]::IsNullOrWhiteSpace($homeDir)) {
        $exeName = if ([Environment]::OSVersion.Platform -eq [PlatformID]::Win32NT) { 'nishdrop.exe' } else { 'nishdrop' }
        [void]$candidates.Add((Join-Path (Join-Path (Join-Path $homeDir '.nishdrop') 'bin') $exeName))
    }
    foreach ($c in $candidates) {
        if (-not [string]::IsNullOrWhiteSpace($c) -and (Test-Path -LiteralPath $c -PathType Leaf)) {
            return (Resolve-Path -LiteralPath $c).Path
        }
    }
    return ''
}

function Invoke-NishDropPing {
    [CmdletBinding()]
    param(
        [string]$BinaryPath = '',
        [int]$TimeoutMs = 4000
    )
    $exe = Resolve-NishDropBinary -OverridePath $BinaryPath
    if ([string]::IsNullOrWhiteSpace($exe)) {
        return [ordered]@{
            Available = $false
            Ok = $false
            Error = 'External nishdrop binary not found on PATH or ~/.nishdrop/bin.'
        }
    }
    $psi = [System.Diagnostics.ProcessStartInfo]::new()
    $psi.FileName = $exe
    $psi.Arguments = 'serve'
    $psi.UseShellExecute = $false
    $psi.CreateNoWindow = $true
    $psi.RedirectStandardInput = $true
    $psi.RedirectStandardOutput = $true
    $psi.RedirectStandardError = $false

    $proc = $null
    try {
        $proc = [System.Diagnostics.Process]::Start($psi)
        if ($null -eq $proc) {
            return [ordered]@{ Available = $true; Ok = $false; Error = 'Failed to start nishdrop serve.' }
        }
        $proc.StandardInput.WriteLine('{"cmd":"ping","id":"1"}')
        $proc.StandardInput.WriteLine('{"cmd":"quit"}')
        $proc.StandardInput.Flush()

        $ready = $null
        $pong = $null
        $deadline = [DateTime]::UtcNow.AddMilliseconds([Math]::Max(1000, $TimeoutMs))
        while ([DateTime]::UtcNow -lt $deadline) {
            $rem = [int][Math]::Max(100, ($deadline - [DateTime]::UtcNow).TotalMilliseconds)
            $t = $proc.StandardOutput.ReadLineAsync()
            if (-not $t.Wait($rem)) { break }
            $line = $t.Result
            if ($null -eq $line) { break }
            $trimmed = $line.Trim()
            if (-not $trimmed) { continue }
            $obj = $null
            try { $obj = $trimmed | ConvertFrom-Json } catch { continue }
            if ($null -eq $obj) { continue }
            $evProp = $obj.PSObject.Properties['event']
            if ($null -eq $evProp) { continue }
            $evName = [string]$evProp.Value
            if ($evName -eq 'ready') { $ready = $obj }
            if ($evName -eq 'pong') { $pong = $obj }
            if ($evName -eq 'bye') { break }
        }
        [void]$proc.WaitForExit(1500)
        $verProp = if ($ready) { $ready.PSObject.Properties['version'] } else { $null }
        $protoProp = if ($ready) { $ready.PSObject.Properties['protocolVersion'] } else { $null }
        return [ordered]@{
            Available = $true
            Ok = ($null -ne $ready -and $null -ne $pong)
            Version = if ($verProp) { [string]$verProp.Value } else { '' }
            ProtocolVersion = if ($protoProp) { [int]$protoProp.Value } else { 0 }
            AppId = $script:NishDropAppId
        }
    } finally {
        if ($null -ne $proc) {
            try {
                if (-not $proc.HasExited) { $proc.Kill() }
            } catch { }
            try { $proc.Dispose() } catch { }
        }
    }
}

function Invoke-NishDropProbe {
    [CmdletBinding()]
    param(
        [string]$BinaryPath = '',
        [int]$TimeoutMs = 12000
    )
    $exe = Resolve-NishDropBinary -OverridePath $BinaryPath
    if ([string]::IsNullOrWhiteSpace($exe)) {
        return [ordered]@{
            Available = $false
            Ok = $false
            Error = 'External nishdrop binary not found on PATH or ~/.nishdrop/bin.'
        }
    }
    $psi = [System.Diagnostics.ProcessStartInfo]::new()
    $psi.FileName = $exe
    $psi.Arguments = 'serve'
    $psi.UseShellExecute = $false
    $psi.CreateNoWindow = $true
    $psi.RedirectStandardInput = $true
    $psi.RedirectStandardOutput = $true
    $psi.RedirectStandardError = $false

    $proc = $null
    try {
        $proc = [System.Diagnostics.Process]::Start($psi)
        if ($null -eq $proc) {
            return [ordered]@{ Available = $true; Ok = $false; Error = 'Failed to start nishdrop serve.' }
        }
        try {
            $proc.StandardInput.WriteLine('{"cmd":"probe","id":"probe-ps"}')
            $proc.StandardInput.Flush()
        } catch {
            return [ordered]@{ Available = $true; Ok = $false; Error = 'Failed to write probe command to nishdrop serve.' }
        }

        $probeObj = $null
        $deadline = [DateTime]::UtcNow.AddMilliseconds([Math]::Max(2000, $TimeoutMs))
        while ([DateTime]::UtcNow -lt $deadline) {
            $rem = [int][Math]::Max(100, ($deadline - [DateTime]::UtcNow).TotalMilliseconds)
            $t = $proc.StandardOutput.ReadLineAsync()
            if (-not $t.Wait($rem)) { break }
            $line = $t.Result
            if ($null -eq $line) { break }
            $trimmed = $line.Trim()
            if (-not $trimmed) { continue }
            $obj = $null
            try { $obj = $trimmed | ConvertFrom-Json } catch { continue }
            if ($null -eq $obj) { continue }
            $evProp = $obj.PSObject.Properties['event']
            if ($null -ne $evProp -and [string]$evProp.Value -eq 'probe_result') {
                $probeObj = $obj
                break
            }
        }
        try {
            $proc.StandardInput.WriteLine('{"cmd":"quit"}')
            $proc.StandardInput.Flush()
        } catch { }
        [void]$proc.WaitForExit(1500)

        if ($null -eq $probeObj) {
            return [ordered]@{ Available = $true; Ok = $false; Error = 'Timed out waiting for probe_result.' }
        }
        $okProp = $probeObj.PSObject.Properties['ok']
        $roomOk = $probeObj.PSObject.Properties['roomApiOk']
        $roomMs = $probeObj.PSObject.Properties['roomApiMs']
        $rtOk = $probeObj.PSObject.Properties['realtimeOk']
        $rtMs = $probeObj.PSObject.Properties['realtimeMs']
        $autoOk = $probeObj.PSObject.Properties['autoConfigOk']
        return [ordered]@{
            Available = $true
            Ok = if ($okProp -and $null -ne $okProp.Value) { [bool]$okProp.Value } else { $false }
            RoomApiOk = if ($roomOk -and $null -ne $roomOk.Value) { [bool]$roomOk.Value } else { $false }
            RoomApiMs = if ($roomMs -and $null -ne $roomMs.Value) { [int]$roomMs.Value } else { -1 }
            RealtimeOk = if ($rtOk -and $null -ne $rtOk.Value) { [bool]$rtOk.Value } else { $false }
            RealtimeMs = if ($rtMs -and $null -ne $rtMs.Value) { [int]$rtMs.Value } else { -1 }
            AutoConfigOk = if ($autoOk -and $null -ne $autoOk.Value) { [bool]$autoOk.Value } else { $false }
            AppId = $script:NishDropAppId
        }
    } finally {
        if ($null -ne $proc) {
            try {
                if (-not $proc.HasExited) { $proc.Kill() }
            } catch { }
            try { $proc.Dispose() } catch { }
        }
    }
}
