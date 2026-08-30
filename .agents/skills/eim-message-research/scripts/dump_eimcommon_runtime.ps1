param(
    [string]$AppPath,
    [ValidateSet("eIM.exe", "eIMCommon.dll", "eIMCore.dll", "eIMUIForms.dll")]
    [string]$ModuleName = "eIMCommon.dll",
    [string]$OutputPath = (Join-Path ([System.IO.Path]::GetTempPath()) ("eim-module-runtime-{0}.bin" -f (Get-Date -Format "yyyyMMdd-HHmmss")))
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
    return $eim
}

$eim = Assert-EimLoggedIn
if (-not $AppPath) {
    $AppPath = Split-Path -Parent $eim.Path
}
$AppPath = [System.IO.Path]::GetFullPath($AppPath)
$resolvedOutput = [System.IO.Path]::GetFullPath($OutputPath)
$repositoryRoot = [System.IO.Path]::GetFullPath((Join-Path $PSScriptRoot "..\..\..\.."))
$repositoryPrefix = $repositoryRoot.TrimEnd('\') + '\'
if ($resolvedOutput.StartsWith($repositoryPrefix, [System.StringComparison]::OrdinalIgnoreCase)) {
    throw "Runtime module dumps must be stored outside the repository."
}
if (Test-Path -LiteralPath $resolvedOutput) {
    throw "OutputPath already exists: $resolvedOutput"
}

if ([Environment]::Is64BitProcess) {
    $x86PowerShell = Join-Path $env:WINDIR "SysWOW64\WindowsPowerShell\v1.0\powershell.exe"
    & $x86PowerShell -NoProfile -ExecutionPolicy Bypass -File $PSCommandPath `
        -AppPath $AppPath -ModuleName $ModuleName -OutputPath $resolvedOutput
    exit $LASTEXITCODE
}

Add-Type -TypeDefinition @"
using System;
using System.Runtime.InteropServices;

public static class EimRuntimeModule {
    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    public static extern bool SetDllDirectory(string path);

    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    public static extern IntPtr LoadLibrary(string path);
}
"@

$qtPath = Join-Path $AppPath "Qt5Core.dll"
$protocolPath = Join-Path $AppPath $ModuleName
if (-not (Test-Path -LiteralPath $qtPath -PathType Leaf) -or
    -not (Test-Path -LiteralPath $protocolPath -PathType Leaf)) {
    throw "Qt5Core.dll and the selected module were not found below AppPath."
}

[EimRuntimeModule]::SetDllDirectory($AppPath) | Out-Null
if ([EimRuntimeModule]::LoadLibrary($qtPath) -eq [IntPtr]::Zero -or
    [EimRuntimeModule]::LoadLibrary($protocolPath) -eq [IntPtr]::Zero) {
    throw "Failed to load the local protocol libraries."
}

$module = [Diagnostics.Process]::GetCurrentProcess().Modules |
    Where-Object { $_.ModuleName -ieq $ModuleName } |
    Select-Object -First 1
if (-not $module -or $module.ModuleMemorySize -lt 1) {
    throw "The loaded eIMCommon module was not found."
}

$bytes = [byte[]]::new($module.ModuleMemorySize)
[Runtime.InteropServices.Marshal]::Copy($module.BaseAddress, $bytes, 0, $bytes.Length)
[System.IO.File]::WriteAllBytes($resolvedOutput, $bytes)

Assert-EimLoggedIn | Out-Null
$summary = [ordered]@{
    module = $ModuleName
    output = $resolvedOutput
    bytes = $bytes.Length
    image_base = "0x{0:x8}" -f $module.BaseAddress.ToInt64()
}
Write-Output ("EIM_MODULE_RUNTIME " + ($summary | ConvertTo-Json -Compress))
