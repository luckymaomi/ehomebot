param(
    [Parameter(Mandatory = $true)]
    [ValidateSet("getSessionInfoPage", "queryMsgSession", "queryRoamingDetail", "queryRoamingByGroupId")]
    [string]$Endpoint,

    [Parameter(Mandatory = $true)]
    [string]$CapturePath,

    [string]$JsonData,
    [string]$JsonDataBase64,
    [switch]$ReuseLatestJson,
    [ValidateSet("pkcs1v15", "oaep-sha1", "oaep-sha256")]
    [string]$RsaPadding = "pkcs1v15",
    [switch]$ShowPlaintext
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
if (-not (Test-Path -LiteralPath $resolvedCapture -PathType Leaf)) {
    throw "Capture not found: $resolvedCapture"
}
if ($JsonData -and $JsonDataBase64) {
    throw "Provide only one of JsonData and JsonDataBase64."
}
if ($JsonDataBase64) {
    $JsonData = [System.Text.Encoding]::UTF8.GetString(
        [System.Convert]::FromBase64String($JsonDataBase64)
    )
}
if (-not $JsonData -and -not $ReuseLatestJson) {
    throw "Provide JsonData/JsonDataBase64 or explicitly select ReuseLatestJson."
}

$mitmdump = Join-Path $env:ProgramFiles "mitmproxy\bin\mitmdump.exe"
$addon = Join-Path $PSScriptRoot "probe_cloud_read.py"
try {
    $env:EIM_READ_ENDPOINT = $Endpoint
    $env:EIM_RSA_PADDING = $RsaPadding
    if ($JsonData) { $env:EIM_READ_JSON = $JsonData }
    if ($ReuseLatestJson) { $env:EIM_REUSE_LATEST_JSON = "1" }
    if ($ShowPlaintext) { $env:EIM_SHOW_PLAINTEXT = "1" }
    $probeOutput = @(& $mitmdump -q -nr $resolvedCapture -s $addon 2>&1)
    $probeOutput | Write-Output
    $completed = $probeOutput | Select-String -SimpleMatch 'EIM_READ_PROBE {"status":"completed"'
    if ($LASTEXITCODE -ne 0 -or -not $completed) {
        throw "Read probe did not report a completed request."
    }
}
finally {
    Remove-Item Env:EIM_READ_ENDPOINT -ErrorAction SilentlyContinue
    Remove-Item Env:EIM_RSA_PADDING -ErrorAction SilentlyContinue
    Remove-Item Env:EIM_READ_JSON -ErrorAction SilentlyContinue
    Remove-Item Env:EIM_REUSE_LATEST_JSON -ErrorAction SilentlyContinue
    Remove-Item Env:EIM_SHOW_PLAINTEXT -ErrorAction SilentlyContinue
    Assert-EimLoggedIn
}
