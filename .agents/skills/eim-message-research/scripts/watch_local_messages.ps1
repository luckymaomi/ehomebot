param(
    [string]$OutputPath,
    [ValidateRange(0.1, 60.0)]
    [double]$Interval = 1.0,
    [string]$ConversationId,
    [string]$ConversationTitle,
    [string]$Contains,
    [switch]$FromStart,
    [switch]$PrintRecords
)

$ErrorActionPreference = "Stop"
$watcher = Join-Path $PSScriptRoot "watch_local_messages.py"
$arguments = [System.Collections.Generic.List[string]]::new()
$arguments.Add($watcher)
$arguments.Add("--interval")
$arguments.Add($Interval.ToString([System.Globalization.CultureInfo]::InvariantCulture))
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
if ($Contains) {
    $arguments.Add("--contains")
    $arguments.Add($Contains)
}
if ($FromStart) { $arguments.Add("--from-start") }
if ($PrintRecords) { $arguments.Add("--print-records") }

& python @arguments
exit $LASTEXITCODE
