param(
    [string]$LogPath = "$env:LOCALAPPDATA\Csair\eIM\log\$(Get-Date -Format 'yyyyMMdd').log",
    [int]$BusinessType = 0,
    [int]$ConnectTimeoutMs = 750,
    [int]$ReadTimeoutMs = 1000
)

$ErrorActionPreference = 'Stop'
$pipeName = 'com.csair.ehome.protocal'
$lines = @(Get-Content -LiteralPath $LogPath -Encoding Default)
$url = $null

for ($index = 0; $index -lt $lines.Count; $index++) {
    $match = [regex]::Match($lines[$index], 'eIMCustomProtocol::on_recvData:328.*"(ehome:///[^"\s]+)')
    if (-not $match.Success) { continue }
    $nextLines = $lines[($index + 1)..([Math]::Min($lines.Count - 1, $index + 8))] -join "`n"
    if ($nextLines -match ('"businessType":' + $BusinessType + '(?:,|\})')) {
        $url = $match.Groups[1].Value
    }
}

if (-not $url) {
    [pscustomobject]@{ status = 'no_safe_replay_candidate'; business_type = $BusinessType } | ConvertTo-Json -Compress
    exit 2
}

$beforeLineCount = $lines.Count
$client = $null
$response = [byte[]]::new(4096)
try {
    $client = [System.IO.Pipes.NamedPipeClientStream]::new(
        '.', $pipeName, [System.IO.Pipes.PipeDirection]::InOut,
        [System.IO.Pipes.PipeOptions]::Asynchronous)
    $client.Connect($ConnectTimeoutMs)
    $request = [Text.Encoding]::UTF8.GetBytes($url)
    $client.Write($request, 0, $request.Length)
    $client.Flush()
    $readTask = $client.ReadAsync($response, 0, $response.Length)
    $read = if ($readTask.Wait($ReadTimeoutMs)) { $readTask.Result } else { 0 }
} finally {
    if ($null -ne $client) { $client.Dispose() }
}

Start-Sleep -Milliseconds 300
$newLog = @(Get-Content -LiteralPath $LogPath -Encoding Default | Select-Object -Skip $beforeLineCount)
$protocolFunctions = @($newLog | Select-String -Pattern 'eIMCustomProtocol::[^:\]]+' | ForEach-Object {
    [regex]::Match($_.Line, 'eIMCustomProtocol::([^:\]]+)').Groups[1].Value
} | Select-Object -Unique)
$text = [Text.Encoding]::UTF8.GetString($response, 0, $read)
$serverStatus = $null
if ($text -match 'e:///([A-Za-z0-9+/=]+)') {
    try { $serverStatus = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($Matches[1])) } catch { }
}
[pscustomobject]@{
    status = 'replayed'
    pipe = $pipeName
    business_type = $BusinessType
    request_shape = 'raw_utf8_ehome_url'
    request_bytes = $request.Length
    response_bytes = $read
    response_shape = if ($serverStatus) { 'ehome_server_status' } else { 'other_or_empty' }
    server_status = $serverStatus
    client_protocol_functions = $protocolFunctions
    build_send_msg_req_count = @($newLog | Where-Object { $_ -match 'buildSendMsgReq' }).Count
    send_msg_ack_count = @($newLog | Where-Object { $_ -match 'SendMsgAck' }).Count
    client_warning_count = @($newLog | Where-Object { $_ -match ' WARN\[' }).Count
    client_error_count = @($newLog | Where-Object { $_ -match ' ERROR\[' }).Count
} | ConvertTo-Json -Compress
