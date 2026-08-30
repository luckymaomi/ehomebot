param(
    [Parameter(Mandatory = $true)]
    [string]$CapturePath,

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
$logoutMessage = [System.Text.Encoding]::UTF8.GetString(
    [System.Convert]::FromBase64String("5qOA5rWL5Yiw6YCA5Ye655m75b2V77yM5bey5YGc5q2i")
)
$loginText = [System.Text.Encoding]::UTF8.GetString(
    [System.Convert]::FromBase64String("55m75b2V")
)

function Assert-EimLoggedIn {
    $eim = Get-Process -Name eIM -ErrorAction SilentlyContinue | Select-Object -First 1
    if (-not $eim -or $eim.MainWindowTitle.Contains($loginText)) {
        Write-Output $logoutMessage
        exit 2
    }
}

Assert-EimLoggedIn
$resolvedCapture = [System.IO.Path]::GetFullPath($CapturePath)
if (-not $OutputPath) {
    $repositoryRoot = [System.IO.Path]::GetFullPath(
        (Join-Path $PSScriptRoot "..\..\..\..")
    )
    $outputDirectory = Join-Path $repositoryRoot "research-output"
    $OutputPath = Join-Path $outputDirectory (
        "ehome2api-history-{0}.ndjson" -f (Get-Date -Format "yyyyMMdd-HHmmss")
    )
}
$resolvedOutput = [System.IO.Path]::GetFullPath($OutputPath)
if (-not (Test-Path -LiteralPath $resolvedCapture -PathType Leaf)) {
    throw "Capture not found: $resolvedCapture"
}
if (Test-Path -LiteralPath $resolvedOutput) {
    throw "Output already exists: $resolvedOutput"
}
$outputParent = Split-Path -Parent $resolvedOutput
[void](New-Item -ItemType Directory -Path $outputParent -Force)
Write-Output "EIM_HISTORY_OUTPUT $resolvedOutput"

$mitmdump = Join-Path $env:ProgramFiles "mitmproxy\bin\mitmdump.exe"
$addon = Join-Path $PSScriptRoot "export_cloud_history.py"
$contextBuilder = Join-Path $PSScriptRoot "export_local_context.py"
$contextPath = $resolvedOutput + ".context.json"
if (Test-Path -LiteralPath $contextPath) {
    throw "Context output already exists: $contextPath"
}
try {
    & python $contextBuilder --output $contextPath
    if ($LASTEXITCODE -ne 0) {
        throw "Local context export failed with exit code $LASTEXITCODE"
    }
    $env:EIM_HISTORY_OUTPUT = $resolvedOutput
    $env:EIM_HISTORY_CONTEXT = $contextPath
    $env:EIM_HISTORY_PAGE_SIZE = $PageSize.ToString()
    $env:EIM_HISTORY_DETAIL_BATCH_SIZE = $DetailBatchSize.ToString()
    $env:EIM_HISTORY_MAX_PAGES = $MaxPages.ToString()
    if ($ConversationId) { $env:EIM_HISTORY_CONVERSATION_ID = $ConversationId }
    if ($ConversationTitle) { $env:EIM_HISTORY_CONVERSATION_TITLE = $ConversationTitle }
    $exportOutput = [System.Collections.Generic.List[string]]::new()
    & $mitmdump -q -nr $resolvedCapture -s $addon 2>&1 | ForEach-Object {
        $line = $_.ToString()
        $exportOutput.Add($line)
        Write-Output $line
    }
    $mitmdumpExitCode = $LASTEXITCODE
    $accepted = $exportOutput | Select-String -SimpleMatch 'EIM_HISTORY_EXPORT {"status":"completed"'
    if ($MaxPages -gt 0) {
        $accepted = $accepted -or [bool](
            $exportOutput | Select-String -SimpleMatch 'EIM_HISTORY_EXPORT {"status":"limited"'
        )
    }
    $accountMismatch = $exportOutput | Select-String -SimpleMatch (
        "capture authentication does not match the current account"
    )
    if ($accountMismatch) {
        throw "Capture belongs to a different login. Capture fresh traffic after switching accounts."
    }
    if ($mitmdumpExitCode -ne 0 -or -not $accepted) {
        throw "Cloud history export did not report completion."
    }
}
finally {
    Remove-Item Env:EIM_HISTORY_OUTPUT -ErrorAction SilentlyContinue
    Remove-Item Env:EIM_HISTORY_CONTEXT -ErrorAction SilentlyContinue
    Remove-Item Env:EIM_HISTORY_PAGE_SIZE -ErrorAction SilentlyContinue
    Remove-Item Env:EIM_HISTORY_DETAIL_BATCH_SIZE -ErrorAction SilentlyContinue
    Remove-Item Env:EIM_HISTORY_MAX_PAGES -ErrorAction SilentlyContinue
    Remove-Item Env:EIM_HISTORY_CONVERSATION_ID -ErrorAction SilentlyContinue
    Remove-Item Env:EIM_HISTORY_CONVERSATION_TITLE -ErrorAction SilentlyContinue
    Assert-EimLoggedIn
}
