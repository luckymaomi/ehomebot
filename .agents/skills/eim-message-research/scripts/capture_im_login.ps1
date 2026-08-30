param(
    [string]$OutputPath = (Join-Path ([System.IO.Path]::GetTempPath()) ("eim-im-login-{0}.pcapng" -f (Get-Date -Format "yyyyMMdd-HHmmss"))),
    [ValidateSet("Inbound", "Outbound")]
    [string]$Direction = "Outbound",
    [switch]$HandshakeOnly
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

function Get-ImConnection {
    param([Diagnostics.Process]$Process)

    $connections = @(Get-NetTCPConnection -OwningProcess $Process.Id -State Established -ErrorAction SilentlyContinue |
        Where-Object {
            $_.RemotePort -notin @(80, 443) -and
            $_.RemoteAddress -notin @("127.0.0.1", "::1")
        })
    if ($connections.Count -ne 1) {
        $candidates = @($connections | ForEach-Object { "$($_.RemoteAddress):$($_.RemotePort)" }) -join ", "
        throw "Expected exactly one established eIM IM connection; candidates: $candidates"
    }
    return $connections[0]
}

$principal = [Security.Principal.WindowsPrincipal]::new(
    [Security.Principal.WindowsIdentity]::GetCurrent()
)
if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    throw "PktMon capture requires an elevated PowerShell window."
}

Get-LoggedInEim | Out-Null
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

$personalMarker = "by-agent-login-personal-{0}" -f (Get-Date -Format "yyyyMMdd-HHmmss")
$groupMarker = "by-agent-login-group-{0}" -f (Get-Date -Format "yyyyMMdd-HHmmss")
$captureStarted = $false

Write-Output "EIM_LOGIN_TCP_ETL $etlPath"
Write-Output "EIM_LOGIN_TCP_OUTPUT $resolvedOutput"
try {
    & pktmon start --capture --comp nics --pkt-size 0 --file-name $etlPath --file-size 256 --log-mode circular | Out-Null
    if ($LASTEXITCODE -ne 0) {
        throw "PktMon failed to start with exit code $LASTEXITCODE."
    }
    $captureStarted = $true

    Read-Host "Restart eIM, wait for successful login, then press Enter"
    $eim = Get-LoggedInEim
    $connection = Get-ImConnection $eim
    Write-Output "EIM_LOGIN_TCP_CONNECTION $($connection.LocalAddress):$($connection.LocalPort) -> $($connection.RemoteAddress):$($connection.RemotePort)"
    if ($HandshakeOnly) {
        Write-Output "EIM_LOGIN_TCP_MODE HandshakeOnly"
    }
    elseif ($Direction -eq "Outbound") {
        Write-Output "EIM_LOGIN_TCP_PERSONAL_MARKER $personalMarker"
        Write-Output "EIM_LOGIN_TCP_GROUP_MARKER $groupMarker"
        Read-Host "In eIM, send the full PERSONAL marker FROM this account TO the authorized personal chat. Then press Enter here"
        Get-LoggedInEim | Out-Null
        Read-Host "In eIM, send the full GROUP marker FROM this account TO the authorized group. Then press Enter here"
        Get-LoggedInEim | Out-Null
    }
    else {
        Write-Output "EIM_LOGIN_TCP_PERSONAL_MARKER $personalMarker"
        Write-Output "EIM_LOGIN_TCP_GROUP_MARKER $groupMarker"
        Read-Host "Send the full PERSONAL marker FROM the authorized peer TO this eIM account. Then press Enter here"
        Get-LoggedInEim | Out-Null
        Read-Host "Send the full GROUP marker FROM the authorized peer in the group. Then press Enter here"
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

Write-Output "EIM_LOGIN_TCP_CAPTURE_COMPLETE $resolvedOutput"
Write-Output "EIM_LOGIN_TCP_DIRECTION $Direction"
$analyze = "python `"$PSScriptRoot\summarize_im_tcp_capture.py`" `"$resolvedOutput`" --port $($connection.RemotePort) --local-address `"$($connection.LocalAddress)`" --remote-address `"$($connection.RemoteAddress)`""
if (-not $HandshakeOnly) {
    $analyze += " --contains `"$personalMarker`" --contains `"$groupMarker`""
}
Write-Output "EIM_LOGIN_TCP_ANALYZE $analyze"
