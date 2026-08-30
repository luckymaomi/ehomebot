param(
    [string]$OutputPath = (Join-Path ([System.IO.Path]::GetTempPath()) ("eim-im-tcp-{0}.pcapng" -f (Get-Date -Format "yyyyMMdd-HHmmss"))),
    [ValidateRange(0, 65535)]
    [int]$RemotePort = 0,
    [ValidateRange(0, 300)]
    [int]$DurationSeconds = 0
)

$ErrorActionPreference = "Stop"
$logoutMessage = [System.Text.Encoding]::UTF8.GetString(
    [System.Convert]::FromBase64String("5qOA5rWL5Yiw6YCA5Ye655m75b2V77yM5bey5YGc5q2i")
)
$loginText = [System.Text.Encoding]::UTF8.GetString(
    [System.Convert]::FromBase64String("55m75b2V")
)

function Get-LoggedInEim {
    $process = Get-Process -Name eIM -ErrorAction SilentlyContinue | Select-Object -First 1
    if (-not $process -or $process.MainWindowTitle.Contains($loginText)) {
        Write-Output $logoutMessage
        exit 2
    }
    return $process
}

$principal = [Security.Principal.WindowsPrincipal]::new(
    [Security.Principal.WindowsIdentity]::GetCurrent()
)
if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    throw "PktMon capture requires an elevated PowerShell window."
}

$eim = Get-LoggedInEim
$connections = @(Get-NetTCPConnection -OwningProcess $eim.Id -State Established -ErrorAction SilentlyContinue)
if ($RemotePort -gt 0) {
    $connections = @($connections | Where-Object { $_.RemotePort -eq $RemotePort })
}
else {
    $connections = @($connections | Where-Object {
        $_.RemotePort -notin @(80, 443) -and
        $_.RemoteAddress -notin @("127.0.0.1", "::1")
    })
}
if ($connections.Count -ne 1) {
    $candidates = @($connections | ForEach-Object { "$($_.RemoteAddress):$($_.RemotePort)" }) -join ", "
    throw "Expected exactly one established eIM IM connection; candidates: $candidates"
}
$connection = $connections[0]
$RemotePort = $connection.RemotePort

$resolvedOutput = [System.IO.Path]::GetFullPath($OutputPath)
if ([System.IO.Path]::GetExtension($resolvedOutput) -ne ".pcapng") {
    throw "OutputPath must use the .pcapng extension."
}
$repositoryRoot = [System.IO.Path]::GetFullPath((Join-Path $PSScriptRoot "..\..\..\.."))
$repositoryPrefix = $repositoryRoot.TrimEnd('\') + '\'
if ($resolvedOutput.StartsWith($repositoryPrefix, [System.StringComparison]::OrdinalIgnoreCase)) {
    throw "Raw packet captures must be stored outside the repository."
}

$outputDirectory = Split-Path -Parent $resolvedOutput
if (-not (Test-Path -LiteralPath $outputDirectory -PathType Container)) {
    New-Item -ItemType Directory -Path $outputDirectory | Out-Null
}
if (Test-Path -LiteralPath $resolvedOutput) {
    throw "OutputPath already exists: $resolvedOutput"
}
$etlPath = [System.IO.Path]::ChangeExtension($resolvedOutput, ".etl")
if (Test-Path -LiteralPath $etlPath) {
    throw "ETL path already exists: $etlPath"
}

$personalMarker = "by-agent-personal-{0}" -f (Get-Date -Format "yyyyMMdd-HHmmss")
$groupMarker = "by-agent-group-{0}" -f (Get-Date -Format "yyyyMMdd-HHmmss")
$captureStarted = $false

Write-Output "EIM_TCP_CONNECTION $($connection.LocalAddress):$($connection.LocalPort) -> $($connection.RemoteAddress):$($connection.RemotePort)"
Write-Output "EIM_TCP_ETL $etlPath"
Write-Output "EIM_TCP_OUTPUT $resolvedOutput"

try {
    & pktmon start --capture --comp nics --pkt-size 0 --file-name $etlPath --file-size 256 --log-mode circular | Out-Null
    if ($LASTEXITCODE -ne 0) {
        throw "PktMon failed to start with exit code $LASTEXITCODE."
    }
    $captureStarted = $true

    Write-Output "EIM_TCP_PERSONAL_MARKER $personalMarker"
    Write-Output "EIM_TCP_GROUP_MARKER $groupMarker"
    if ($DurationSeconds -gt 0) {
        Write-Output "EIM_TCP_CAPTURE_READY $DurationSeconds"
        Start-Sleep -Seconds $DurationSeconds
        Get-LoggedInEim | Out-Null
    }
    else {
        Read-Host "Send the PERSONAL marker to the authorized personal chat, then press Enter"
        Get-LoggedInEim | Out-Null
        Read-Host "Send the GROUP marker to the authorized group chat, then press Enter"
        Get-LoggedInEim | Out-Null
    }
}
finally {
    if ($captureStarted) {
        & pktmon stop | Out-Null
    }
}

Get-LoggedInEim | Out-Null
& pktmon etl2pcap $etlPath --out $resolvedOutput | Out-Null
if ($LASTEXITCODE -ne 0 -or -not (Test-Path -LiteralPath $resolvedOutput -PathType Leaf)) {
    throw "PktMon failed to convert the capture to pcapng."
}

Write-Output "EIM_TCP_CAPTURE_COMPLETE $resolvedOutput"
Write-Output "EIM_TCP_ANALYZE python `"$PSScriptRoot\summarize_im_tcp_capture.py`" `"$resolvedOutput`" --port $RemotePort --local-address `"$($connection.LocalAddress)`" --remote-address `"$($connection.RemoteAddress)`" --contains `"$personalMarker`" --contains `"$groupMarker`""
