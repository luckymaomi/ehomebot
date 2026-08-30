param(
    [Parameter(Position = 0)]
    [string]$Mode,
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

$scripts = Join-Path $PSScriptRoot ".agents\skills\eim-message-research\scripts"
if ($Mode -eq "local") {
    $arguments = @{}
    if ($OutputPath) { $arguments.OutputPath = $OutputPath }
    if ($ConversationId) { $arguments.ConversationId = $ConversationId }
    if ($ConversationTitle) { $arguments.ConversationTitle = $ConversationTitle }
    & (Join-Path $scripts "export_local_history.ps1") @arguments
    exit $LASTEXITCODE
}
if ($Mode -eq "cloud") {
    $arguments = @{
        PageSize = $PageSize
        DetailBatchSize = $DetailBatchSize
        MaxPages = $MaxPages
    }
    if ($OutputPath) { $arguments.OutputPath = $OutputPath }
    if ($ConversationId) { $arguments.ConversationId = $ConversationId }
    if ($ConversationTitle) { $arguments.ConversationTitle = $ConversationTitle }
    & (Join-Path $scripts "export_cloud_history.ps1") @arguments
    exit $LASTEXITCODE
}

Write-Output (Get-Utf8Text "6K+36YCJ5oup5Yqf6IO977yabG9jYWzvvIjmnKzlnLDmlbDmja7lupPljoblj7LvvInmiJYgY2xvdWTvvIjkupHnq6/lhajph4/ljoblj7LvvInjgII=")
Write-Output (Get-Utf8Text "55So5rOV77yacG93ZXJzaGVsbC5leGUgLU5vUHJvZmlsZSAtRXhlY3V0aW9uUG9saWN5IEJ5cGFzcyAtRmlsZSAuXGVob21lMmFwaS5wczEgbG9jYWw=")
Write-Output (Get-Utf8Text "55So5rOV77yacG93ZXJzaGVsbC5leGUgLU5vUHJvZmlsZSAtRXhlY3V0aW9uUG9saWN5IEJ5cGFzcyAtRmlsZSAuXGVob21lMmFwaS5wczEgY2xvdWQ=")
exit 1
