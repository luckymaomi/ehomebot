param(
    [int]$ConnectTimeoutMs = 750,
    [int]$ReadTimeoutMs = 300,
    [int]$MaxBytes = 4096
)

$ErrorActionPreference = 'Stop'

$pipeNames = @(Get-ChildItem '\\.\pipe\' | Where-Object {
    $_.Name -match '^(com\.csair\.ehome\.protocal|xiaoyu\.eim\.csair\.com-\d+|screenShot\.eim\.csair\.com-\d+|textpicker\.eim\.csair\.com-\d+)$'
} | ForEach-Object { $_.Name })

if ($pipeNames.Count -eq 0) {
    [pscustomobject]@{ pipe = $null; status = 'no_target_pipe'; bytes = 0; hex = '' } | ConvertTo-Json -Compress
    exit 0
}

foreach ($name in $pipeNames) {
    $client = $null
    $status = 'error'
    $errorText = ''
    $data = [System.Collections.Generic.List[byte]]::new()
    $declaredLength = 0
    try {
        $client = [System.IO.Pipes.NamedPipeClientStream]::new(
            '.', $name, [System.IO.Pipes.PipeDirection]::In,
            [System.IO.Pipes.PipeOptions]::Asynchronous)
        $client.Connect($ConnectTimeoutMs)
        $status = if ($client.IsConnected) { 'connected' } else { 'not_connected' }
        if ($client.IsConnected) {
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
    } catch [System.IO.IOException] {
        $status = 'io_error'
        $errorText = $_.Exception.GetType().Name
    } catch {
        $status = 'error'
        $errorText = $_.Exception.GetType().Name
    } finally {
        if ($null -ne $client) { $client.Dispose() }
    }

    $hex = (($data | ForEach-Object { $_.ToString('x2') }) -join '')
    [pscustomobject]@{
        pipe = $name
        status = $status
        bytes = $data.Count
        declared_bytes = $declaredLength
        hex = $hex
        text = ([Text.Encoding]::UTF8.GetString($data.ToArray()) -replace '[\x00-\x08\x0B\x0C\x0E-\x1F]', ' ')
        error = $errorText
    } | ConvertTo-Json -Compress
}
