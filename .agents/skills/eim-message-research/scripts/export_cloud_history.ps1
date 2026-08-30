param(
    [string]$OutputPath,
    [string]$ConversationId,
    [string]$ConversationTitle,
    [ValidateRange(1, 100)]
    [int]$PageSize = 50,
    [ValidateRange(1, 35)]
    [int]$DetailBatchSize = 20,
    [ValidateRange(0, 2147483647)]
    [int]$MaxPages = 0
)

$ErrorActionPreference = "Stop"

function Get-Utf8Text([string]$Value) {
    return [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($Value))
}

$logoutMessage = Get-Utf8Text "5qOA5rWL5Yiw6YCA5Ye655m75b2V77yM5bey5YGc5q2i"
$loginText = Get-Utf8Text "55m75b2V"

function Assert-EimLoggedIn {
    $eim = Get-Process -Name eIM -ErrorAction SilentlyContinue | Select-Object -First 1
    if (-not $eim -or $eim.MainWindowTitle.Contains($loginText)) {
        Write-Output $logoutMessage
        exit 2
    }
}

function Find-CommandPath([string]$Name, [string]$Fallback) {
    $command = Get-Command $Name -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($command) {
        return $command.Source
    }
    if ($Fallback -and (Test-Path -LiteralPath $Fallback -PathType Leaf)) {
        return $Fallback
    }
    return $null
}

function Get-LastStatus([System.Collections.Generic.List[string]]$Lines, [string]$Prefix) {
    $line = $Lines | Where-Object { $_.StartsWith($Prefix) } | Select-Object -Last 1
    if (-not $line) {
        return $null
    }
    return $line.Substring($Prefix.Length) | ConvertFrom-Json
}

Assert-EimLoggedIn

$python = Find-CommandPath "python.exe" $null
if (-not $python) {
    throw (Get-Utf8Text "5pyq5om+5YiwIFB5dGhvbuOAguivt+WFiOWuieijhSBQeXRob24gM++8jOeEtuWQjumHjeaWsOi/kOihjOOAgg==")
}
$mitmdump = Find-CommandPath "mitmdump.exe" (Join-Path $env:ProgramFiles "mitmproxy\bin\mitmdump.exe")
if (-not $mitmdump) {
    throw (Get-Utf8Text "5pyq5om+5YiwIG1pdG1kdW1w44CC6K+35YWI5a6J6KOFIG1pdG1wcm94ee+8jOeEtuWQjumHjeaWsOi/kOihjO+8mnB5dGhvbiAtbSBwaXAgaW5zdGFsbCBtaXRtcHJveHk=")
}

$repositoryRoot = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot "..\..\..\.."))
$outputDirectory = Join-Path $repositoryRoot "research-output"
$captureDirectory = Join-Path $outputDirectory "captures"
$timestamp = Get-Date -Format "yyyyMMdd-HHmmss"
if (-not $OutputPath) {
    $OutputPath = Join-Path $outputDirectory ("ehome2api-cloud-history-{0}.ndjson" -f $timestamp)
}
$resolvedOutput = [IO.Path]::GetFullPath($OutputPath)
$resolvedCapture = Join-Path $captureDirectory ("eim-cloud-auth-{0}.mitm" -f $timestamp)
$captureStatusPath = $resolvedCapture + ".status.json"
$contextPath = $resolvedOutput + ".context.json"

foreach ($path in @($resolvedOutput, $resolvedCapture, $captureStatusPath, $contextPath, ($resolvedOutput + ".summary.json"))) {
    if (Test-Path -LiteralPath $path) {
        throw ((Get-Utf8Text "6L6T5Ye65paH5Lu25bey57uP5a2Y5Zyo77yM6K+35pu05o2i6L6T5Ye66Lev5b6E5oiW56e76LWw5pen5paH5Lu277ya") + $path)
    }
}
[void](New-Item -ItemType Directory -Path (Split-Path -Parent $resolvedOutput) -Force)
[void](New-Item -ItemType Directory -Path $captureDirectory -Force)

$captureAddon = Join-Path $PSScriptRoot "capture_cloud_auth.py"
$contextBuilder = Join-Path $PSScriptRoot "export_local_context.py"
$exportAddon = Join-Path $PSScriptRoot "export_cloud_history.py"

Write-Output "EIM_CLOUD_CAPTURE_PATH $resolvedCapture"
Write-Output "EIM_HISTORY_OUTPUT $resolvedOutput"
Write-Output (Get-Utf8Text "6K+35L+d5oyBIGVJTSDnmbvlvZXvvIzlnKjku7vmhI/ogYrlpKnkuK3miZPlvIDljoblj7Lmtojmga/lubblkJHkuIrnv7vliqjkuIDmrKHjgILlrozmiJDlkI7lm57liLDmraTnqpflj6PmjIkgRW50ZXLjgII=")

$env:EIM_CLOUD_CAPTURE_STATUS = $captureStatusPath
try {
    & $mitmdump -q `
        --mode "local:eIM.exe" `
        --save-stream-file $resolvedCapture `
        --set "save_stream_filter=~u /remote-message-client/message/" `
        --set "termlog_verbosity=error" `
        --flow-detail 0 `
        -s $captureAddon
    $captureExitCode = $LASTEXITCODE
}
finally {
    Remove-Item Env:EIM_CLOUD_CAPTURE_STATUS -ErrorAction SilentlyContinue
}

$captureStatus = if (Test-Path -LiteralPath $captureStatusPath -PathType Leaf) {
    Get-Content -Raw -Encoding UTF8 $captureStatusPath | ConvertFrom-Json
} else {
    $null
}
if ($captureStatus -and $captureStatus.status -eq "logged_out") {
    Write-Output $logoutMessage
    exit 2
}
Assert-EimLoggedIn
if ($captureStatus -and $captureStatus.status -eq "runtime_error") {
    throw (Get-Utf8Text "6Ieq5Yqo5o2V6I636L+Q6KGM5byC5bi444CC6K+356Gu6K6kIGVJTSDmraPlnKjov5DooYzvvIznhLblkI7ph43mlrDov5DooYzjgII=")
}
if ($captureStatus -and $captureStatus.status -eq "input_closed") {
    throw (Get-Utf8Text "5pyq5pS25YiwIEVudGVyIOehruiupO+8jOiHquWKqOaNleiOt+W3suWBnOatouOAguivt+WcqCBQb3dlclNoZWxsIOeql+WPo+S4remHjeaWsOi/kOihjOWRveS7pOOAgg==")
}
if ($captureExitCode -ne 0 -or -not $captureStatus -or $captureStatus.status -ne "captured") {
    throw (Get-Utf8Text "5peg5rOV5ZCv5Yqo6Ieq5Yqo5o2V6I6344CC6K+356Gu6K6kIGVJTSDmraPlnKjov5DooYzjgIFtaXRtcHJveHkg5bey5a6J6KOF77yM54S25ZCO6YeN5paw6L+Q6KGM5ZG95Luk44CC")
}
if (-not (Test-Path -LiteralPath $resolvedCapture -PathType Leaf)) {
    throw (Get-Utf8Text "5peg5rOV5ZCv5Yqo6Ieq5Yqo5o2V6I6344CC6K+356Gu6K6kIGVJTSDmraPlnKjov5DooYzjgIFtaXRtcHJveHkg5bey5a6J6KOF77yM54S25ZCO6YeN5paw6L+Q6KGM5ZG95Luk44CC")
}

Write-Output (Get-Utf8Text "5bey56Gu6K6k5pWw5o2u5pyJ5pWI77yM5q2j5Zyo5ouJ5Y+W5LqR56uv5Y6G5Y+y44CC")
Write-Output (Get-Utf8Text "5q2j5Zyo5YeG5aSH5b2T5YmN6LSm5Y+355qE5Lya6K+d5L+h5oGv44CC")
& $python $contextBuilder --output $contextPath
if ($LASTEXITCODE -ne 0) {
    throw (Get-Utf8Text "5YeG5aSH5b2T5YmN6LSm5Y+35L+h5oGv5aSx6LSl44CC6ISa5pys5rKh5pyJ5L+u5pS55pWw5o2u5bqT77yb6K+356Gu6K6kIGVJTSDlt7LnmbvlvZXkuJTmnKzlnLDmlbDmja7lupPlj6/or7vlj5bjgII=")
}
Assert-EimLoggedIn

$env:EIM_HISTORY_OUTPUT = $resolvedOutput
$env:EIM_HISTORY_CONTEXT = $contextPath
$env:EIM_HISTORY_PAGE_SIZE = $PageSize.ToString()
$env:EIM_HISTORY_DETAIL_BATCH_SIZE = $DetailBatchSize.ToString()
$env:EIM_HISTORY_MAX_PAGES = $MaxPages.ToString()
if ($ConversationId) { $env:EIM_HISTORY_CONVERSATION_ID = $ConversationId }
if ($ConversationTitle) { $env:EIM_HISTORY_CONVERSATION_TITLE = $ConversationTitle }
$exportOutput = [System.Collections.Generic.List[string]]::new()
try {
    & $mitmdump -q -nr $resolvedCapture -s $exportAddon 2>&1 | ForEach-Object {
        $line = $_.ToString()
        $exportOutput.Add($line)
        Write-Output $line
    }
    $exportExitCode = $LASTEXITCODE
}
finally {
    Remove-Item Env:EIM_HISTORY_OUTPUT -ErrorAction SilentlyContinue
    Remove-Item Env:EIM_HISTORY_CONTEXT -ErrorAction SilentlyContinue
    Remove-Item Env:EIM_HISTORY_PAGE_SIZE -ErrorAction SilentlyContinue
    Remove-Item Env:EIM_HISTORY_DETAIL_BATCH_SIZE -ErrorAction SilentlyContinue
    Remove-Item Env:EIM_HISTORY_MAX_PAGES -ErrorAction SilentlyContinue
    Remove-Item Env:EIM_HISTORY_CONVERSATION_ID -ErrorAction SilentlyContinue
    Remove-Item Env:EIM_HISTORY_CONVERSATION_TITLE -ErrorAction SilentlyContinue
}

$exportStatus = Get-LastStatus $exportOutput "EIM_HISTORY_EXPORT "
if ($exportStatus -and $exportStatus.status -eq "logged_out") {
    Write-Output $logoutMessage
    exit 2
}
Assert-EimLoggedIn
if ($exportStatus -and $exportStatus.status -eq "login_changed") {
    throw (Get-Utf8Text "5b2T5YmN55m75b2V5Zyo5a+85Ye65pyf6Ze05Y+R55Sf5Y+Y5YyW44CC6K+36YeN5paw6L+Q6KGM5ZG95Luk77yM6ISa5pys5Lya6YeN5paw6I635Y+W55m75b2V5L+h5oGv44CC")
}
if ($exportExitCode -ne 0 -or -not $exportStatus -or $exportStatus.status -eq "failed") {
    $reason = if ($exportStatus -and $exportStatus.error) { $exportStatus.error } else { "No completion status was returned." }
    throw ((Get-Utf8Text "5LqR56uv5Y6G5Y+y5a+85Ye65aSx6LSl44CC5Y6f5Zug77ya") + $reason)
}
if ($exportStatus.status -eq "partial") {
    throw (Get-Utf8Text "5LqR56uv5Y6G5Y+y5Y+q5a+85Ye65LqG6YOo5YiG5YaF5a6544CC5bey5pyJ57uT5p6c5bey5L+d55WZ77yM6K+35p+l55yL5pGY6KaB5paH5Lu25Lit55qE5aSx6LSl5Y6f5Zug44CC")
}
if ($exportStatus.status -notin @("completed", "limited")) {
    throw ((Get-Utf8Text "5LqR56uv5a+85Ye66L+U5Zue5LqG5peg5rOV6K+G5Yir55qE54q25oCB77ya") + $exportStatus.status)
}

Write-Output (Get-Utf8Text "5LqR56uv5Y6G5Y+y5a+85Ye65a6M5oiQ44CC")
Write-Output "EIM_HISTORY_RESULT $resolvedOutput"
Write-Output "EIM_HISTORY_SUMMARY $($resolvedOutput).summary.json"
