param(
    [string]$LoginCapturePath,
    [string]$OutputPath = (Join-Path ((Resolve-Path (Join-Path $PSScriptRoot "..\..\..\..")).Path) ("research-output\eim-network-live-{0}.ndjson" -f (Get-Date -Format "yyyyMMdd-HHmmss"))),
    [double]$Seconds = 0
)

$ErrorActionPreference = "Stop"
$logoutMessage = [Text.Encoding]::UTF8.GetString(
    [Convert]::FromBase64String("5qOA5rWL5Yiw6YCA5Ye655m75b2V77yM5bey5YGc5q2i")
)
$loginText = [Text.Encoding]::UTF8.GetString(
    [Convert]::FromBase64String("55m75b2V")
)

$eim = Get-Process -Name eIM -ErrorAction SilentlyContinue | Select-Object -First 1
if (-not $eim -or $eim.MainWindowTitle.Contains($loginText)) {
    Write-Output $logoutMessage
    exit 2
}

$connections = @(Get-NetTCPConnection -OwningProcess $eim.Id -State Established -ErrorAction SilentlyContinue |
    Where-Object { $_.RemotePort -notin @(80, 443) -and $_.RemoteAddress -notin @("127.0.0.1", "::1") })
if ($connections.Count -ne 1) {
    throw "Expected exactly one active eIM IM connection."
}
$connection = $connections[0]

if (-not $LoginCapturePath) {
    $latest = Get-ChildItem ([IO.Path]::GetTempPath()) -Filter "eim-im-login-*.pcapng" -File |
        Where-Object { $_.LastWriteTime -ge $eim.StartTime } |
        Sort-Object LastWriteTime -Descending |
        Select-Object -First 1
    if (-not $latest) {
        throw "No login capture was found in the system temporary directory."
    }
    $LoginCapturePath = $latest.FullName
}
$resolvedCapture = [IO.Path]::GetFullPath($LoginCapturePath)
if (-not (Test-Path -LiteralPath $resolvedCapture -PathType Leaf)) {
    throw "Login capture was not found: $resolvedCapture"
}

$defaultRoutes = @(Get-NetRoute -AddressFamily IPv4 -DestinationPrefix "0.0.0.0/0" -ErrorAction SilentlyContinue |
    Sort-Object @{ Expression = { $_.RouteMetric + $_.InterfaceMetric } })
$adapter = $null
foreach ($route in $defaultRoutes) {
    $candidate = Get-NetAdapter -InterfaceIndex $route.InterfaceIndex -ErrorAction SilentlyContinue
    if ($candidate -and $candidate.Status -eq "Up") {
        $adapter = $candidate
        break
    }
}
if (-not $adapter) {
    throw "Cannot resolve the active physical adapter for Npcap."
}
$interfaceGuid = [Guid]$adapter.InterfaceGuid
$device = "\Device\NPF_$($interfaceGuid.ToString('B').ToUpperInvariant())"

$resolvedOutput = [IO.Path]::GetFullPath($OutputPath)
$outputDirectory = Split-Path -Parent $resolvedOutput
if (-not (Test-Path -LiteralPath $outputDirectory -PathType Container)) {
    New-Item -ItemType Directory -Path $outputDirectory | Out-Null
}

Write-Output "EIM_NETWORK_CONNECTION $($connection.LocalAddress):$($connection.LocalPort) -> $($connection.RemoteAddress):$($connection.RemotePort)"
Write-Output "EIM_NETWORK_DEVICE $device"
$configPath = Join-Path (Split-Path -Parent $eim.Path) "config\config.ini"
python "$PSScriptRoot\watch_im_tcp_network.py" `
    $resolvedCapture `
    --port $connection.RemotePort `
    --local-address $connection.LocalAddress `
    --remote-address $connection.RemoteAddress `
    --device $device `
    --config $configPath `
    --output $resolvedOutput `
    --seconds $Seconds
exit $LASTEXITCODE
