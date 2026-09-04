param(
    [int]$ConnectTimeoutMs = 750,
    [int]$ReadTimeoutMs = 300,
    [int]$MaxBytes = 4096,
    [string]$HeartbeatJson = '{"cmd":"ping"}',
    [switch]$LengthPrefix
)

$ErrorActionPreference = 'Stop'

$pipeNames = @(Get-ChildItem '\\.\pipe\' | Where-Object {
    $_.Name -match 'eim|ehome'
} | ForEach-Object { $_.Name })

if ($pipeNames.Count -eq 0) {
    [pscustomobject]@{ pipe = $null; status = 'no_target_pipe'; response_bytes = 0; response_hex = ''; error_code = 'NO_TARGET_PIPE' } | ConvertTo-Json -Compress
    exit 0
}

foreach ($name in $pipeNames) {
    $client = $null
    $status = 'error'
    $errorText = ''
    $data = [System.Collections.Generic.List[byte]]::new()
    $declaredLength = 0
    $writeBytes = 0
    $errorCode = ''
    try {
        $client = [System.IO.Pipes.NamedPipeClientStream]::new(
            '.', $name, [System.IO.Pipes.PipeDirection]::InOut,
            [System.IO.Pipes.PipeOptions]::Asynchronous)
        $client.Connect($ConnectTimeoutMs)
        $status = if ($client.IsConnected) { 'connected' } else { 'not_connected' }
        if ($client.IsConnected) {
            $payload = [Text.Encoding]::UTF8.GetBytes($HeartbeatJson)
            $frame = $payload
            if ($LengthPrefix) {
                # eIMIPCServerBase child services use this total-length prefix.
                $frame = [byte[]]::new(4 + $payload.Length)
                [Array]::Copy([BitConverter]::GetBytes([uint32]$frame.Length), 0, $frame, 0, 4)
                [Array]::Copy($payload, 0, $frame, 4, $payload.Length)
            }
            $client.Write($frame, 0, $frame.Length)
            $client.Flush()
            $writeBytes = $frame.Length
            $status = 'heartbeat_sent'

            $header = [byte[]]::new(4)
            $headerTask = $client.ReadAsync($header, 0, $header.Length)
            if (-not $headerTask.Wait($ReadTimeoutMs)) {
                $status = 'read_timeout'
            } elseif ($headerTask.Result -lt 4) {
                $status = 'short_header'
            } else {
                $declaredLength = [BitConverter]::ToUInt32($header, 0)
                if ($declaredLength -lt 4) {
                    $status = 'invalid_frame_length'
                    $readLength = 0
                } else {
                    # The observed length includes this four-byte prefix.
                    $readLength = [Math]::Min([uint32]$MaxBytes, $declaredLength - 4)
                }
                if ($readLength -gt 0) {
                    $buffer = [byte[]]::new($readLength)
                    $readTask = $client.ReadAsync($buffer, 0, $buffer.Length)
                    if ($readTask.Wait($ReadTimeoutMs)) {
                        $count = [Math]::Max(0, [Math]::Min($readTask.Result, $buffer.Length))
                        for ($i = 0; $i -lt $count; $i++) { $data.Add($buffer[$i]) }
                        $status = 'read'
                    } else {
                        $status = 'payload_timeout'
                    }
                } else {
                    $status = 'read_empty_frame'
                }
            }
        }
    } catch [System.TimeoutException] {
        $status = 'connect_timeout'
        $errorCode = 'CONNECT_TIMEOUT'
    } catch [System.IO.IOException] {
        $status = 'io_error'
        $errorText = $_.Exception.Message
        $errorCode = ('IO_0x{0:X8}' -f [uint32]$_.Exception.HResult)
    } catch {
        $status = 'error'
        $errorText = $_.Exception.Message
        $errorCode = ('{0}_0x{1:X8}' -f $_.Exception.GetType().Name, [uint32]$_.Exception.HResult)
    } finally {
        if ($null -ne $client) { $client.Dispose() }
    }

    $hex = (($data | ForEach-Object { $_.ToString('x2') }) -join '')
    $text = [Text.Encoding]::UTF8.GetString($data.ToArray()) -replace '[\x00-\x08\x0B\x0C\x0E-\x1F]', ' '
    $responseJson = $null
    if ($text) {
        try { $responseJson = $text | ConvertFrom-Json -ErrorAction Stop } catch { }
    }
    [pscustomobject]@{
        pipe = $name
        status = $status
        heartbeat = $HeartbeatJson
        request_framing = if ($LengthPrefix) { 'little_endian_total_length' } else { 'raw_utf8' }
        request_frame_bytes = $writeBytes
        response_bytes = $data.Count
        declared_bytes = $declaredLength
        response_hex = $hex
        response_text = $text
        response_json = $responseJson
        error_code = $errorCode
        error = $errorText
    } | ConvertTo-Json -Compress -Depth 8
}
