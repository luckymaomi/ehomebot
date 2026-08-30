param(
    [string]$OutputPath,
    [string]$ConversationId,
    [string]$ConversationTitle
)

$ErrorActionPreference = "Stop"

function Get-Utf8Text([string]$Value) {
    return [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($Value))
}

$python = Get-Command python.exe -ErrorAction SilentlyContinue | Select-Object -First 1
if (-not $python) {
    throw (Get-Utf8Text "5pyq5om+5YiwIFB5dGhvbuOAguivt+WFiOWuieijhSBQeXRob24gM++8jOeEtuWQjumHjeaWsOi/kOihjOOAgg==")
}
$arguments = [System.Collections.Generic.List[string]]::new()
$arguments.Add((Join-Path $PSScriptRoot "export_local_history.py"))
if ($OutputPath) {
    $arguments.Add("--output")
    $arguments.Add([System.IO.Path]::GetFullPath($OutputPath))
}
if ($ConversationId) {
    $arguments.Add("--conversation-id")
    $arguments.Add($ConversationId)
}
if ($ConversationTitle) {
    $arguments.Add("--conversation-title")
    $arguments.Add($ConversationTitle)
}

& $python.Source @arguments
if ($LASTEXITCODE -ne 0) {
    throw (Get-Utf8Text "5pys5Zyw5Y6G5Y+y5a+85Ye65aSx6LSl44CC6K+356Gu6K6kIGVJTSDlt7LnmbvlvZXkuJTmnKzlnLDmlbDmja7lupPlj6/nlKjjgII=")
}
Write-Output (Get-Utf8Text "5pys5Zyw5Y6G5Y+y5a+85Ye65a6M5oiQ44CC")
