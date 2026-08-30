param(
    [string]$OutputPath = (Join-Path ([System.IO.Path]::GetTempPath()) ("eim-cloud-{0}.mitm" -f (Get-Date -Format "yyyyMMdd-HHmmss")))
)

$ErrorActionPreference = "Stop"
$logoutMessage = [System.Text.Encoding]::UTF8.GetString(
    [System.Convert]::FromBase64String("5qOA5rWL5Yiw6YCA5Ye655m75b2V77yM5bey5YGc5q2i")
)
$loginText = [System.Text.Encoding]::UTF8.GetString(
    [System.Convert]::FromBase64String("55m75b2V")
)

$eim = Get-Process -Name eIM -ErrorAction SilentlyContinue | Select-Object -First 1
if (-not $eim -or $eim.MainWindowTitle.Contains($loginText)) {
    Write-Output $logoutMessage
    exit 2
}

$mitmdump = Join-Path $env:ProgramFiles "mitmproxy\bin\mitmdump.exe"
if (-not (Test-Path -LiteralPath $mitmdump -PathType Leaf)) {
    throw "mitmdump not found: $mitmdump"
}

$resolvedOutput = [System.IO.Path]::GetFullPath($OutputPath)
if ([System.IO.Path]::GetExtension($resolvedOutput) -ne ".mitm") {
    throw "OutputPath must use the .mitm extension."
}

Write-Output "Capturing read-only eIM history API traffic to: $resolvedOutput"
try {
    & $mitmdump `
        --mode "local:eIM.exe" `
        --save-stream-file $resolvedOutput `
        --set "save_stream_filter=~u /remote-message-client/message/" `
        --set "termlog_verbosity=error" `
        --flow-detail 0
}
finally {
    $eim = Get-Process -Name eIM -ErrorAction SilentlyContinue | Select-Object -First 1
    if (-not $eim -or $eim.MainWindowTitle.Contains($loginText)) {
        Write-Output $logoutMessage
    }
}
