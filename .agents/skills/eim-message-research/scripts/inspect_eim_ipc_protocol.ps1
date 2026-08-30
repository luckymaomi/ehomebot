param(
    [string]$AppPath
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
if ([Environment]::Is64BitProcess) {
    $x86PowerShell = Join-Path $env:WINDIR "SysWOW64\WindowsPowerShell\v1.0\powershell.exe"
    & $x86PowerShell -NoProfile -ExecutionPolicy Bypass -File $PSCommandPath -AppPath $AppPath
    exit $LASTEXITCODE
}

$qtPath = Join-Path $AppPath "Qt5Core.dll"
$protocolPath = Join-Path $AppPath "eIMCommon.dll"
if (-not (Test-Path -LiteralPath $qtPath -PathType Leaf) -or
    -not (Test-Path -LiteralPath $protocolPath -PathType Leaf)) {
    throw "Qt5Core.dll and eIMCommon.dll were not found below AppPath."
}

Add-Type -TypeDefinition @"
using System;
using System.Runtime.InteropServices;

public static class EimIpcAbi {
    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    public static extern bool SetDllDirectory(string path);

    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    public static extern IntPtr LoadLibrary(string path);

    [DllImport("kernel32.dll", CharSet = CharSet.Ansi, SetLastError = true)]
    public static extern IntPtr GetProcAddress(IntPtr module, string name);

    [UnmanagedFunctionPointer(CallingConvention.ThisCall)]
    public delegate IntPtr ClientConstructor(IntPtr self, int clientAppId, IntPtr parent);

    [UnmanagedFunctionPointer(CallingConvention.ThisCall)]
    public delegate void Destructor(IntPtr self);

    [UnmanagedFunctionPointer(CallingConvention.ThisCall)]
    public delegate IntPtr ByteArrayConstructor(IntPtr self, IntPtr data, int size);

    [UnmanagedFunctionPointer(CallingConvention.Cdecl)]
    public delegate IntPtr DocumentFromJson(IntPtr result, IntPtr json, IntPtr error);

    [UnmanagedFunctionPointer(CallingConvention.ThisCall)]
    public delegate IntPtr DocumentObject(IntPtr self, IntPtr result);

    [UnmanagedFunctionPointer(CallingConvention.ThisCall)]
    public delegate IntPtr FormPackArray(IntPtr self, IntPtr result, IntPtr jsonObject);

    [UnmanagedFunctionPointer(CallingConvention.ThisCall)]
    public delegate int ByteArraySize(IntPtr self);

    [UnmanagedFunctionPointer(CallingConvention.ThisCall)]
    public delegate IntPtr ByteArrayConstData(IntPtr self);
}
"@

function Get-NativeDelegate {
    param(
        [IntPtr]$Module,
        [string]$Name,
        [type]$Type
    )

    $address = [EimIpcAbi]::GetProcAddress($Module, $Name)
    if ($address -eq [IntPtr]::Zero) {
        throw "Required export was not found: $Name"
    }
    return [Runtime.InteropServices.Marshal]::GetDelegateForFunctionPointer($address, $Type)
}

[EimIpcAbi]::SetDllDirectory($AppPath) | Out-Null
$qt = [EimIpcAbi]::LoadLibrary($qtPath)
$protocol = [EimIpcAbi]::LoadLibrary($protocolPath)
if ($qt -eq [IntPtr]::Zero -or $protocol -eq [IntPtr]::Zero) {
    throw "Failed to load the local protocol libraries."
}

$byteArrayConstructor = Get-NativeDelegate $qt "??0QByteArray@@QAE@PBDH@Z" ([type][EimIpcAbi+ByteArrayConstructor])
$byteArrayDestructor = Get-NativeDelegate $qt "??1QByteArray@@QAE@XZ" ([type][EimIpcAbi+Destructor])
$byteArraySize = Get-NativeDelegate $qt "?size@QByteArray@@QBEHXZ" ([type][EimIpcAbi+ByteArraySize])
$byteArrayConstData = Get-NativeDelegate $qt "?constData@QByteArray@@QBEPBDXZ" ([type][EimIpcAbi+ByteArrayConstData])
$documentFromJson = Get-NativeDelegate $qt "?fromJson@QJsonDocument@@SA?AV1@ABVQByteArray@@PAUQJsonParseError@@@Z" ([type][EimIpcAbi+DocumentFromJson])
$documentObject = Get-NativeDelegate $qt "?object@QJsonDocument@@QBE?AVQJsonObject@@XZ" ([type][EimIpcAbi+DocumentObject])
$documentDestructor = Get-NativeDelegate $qt "??1QJsonDocument@@QAE@XZ" ([type][EimIpcAbi+Destructor])
$objectDestructor = Get-NativeDelegate $qt "??1QJsonObject@@QAE@XZ" ([type][EimIpcAbi+Destructor])
$clientConstructor = Get-NativeDelegate $protocol "??0eIMIPCClientBase@@QAE@HPAVQObject@@@Z" ([type][EimIpcAbi+ClientConstructor])
$clientDestructor = Get-NativeDelegate $protocol "??1eIMIPCClientBase@@UAE@XZ" ([type][EimIpcAbi+Destructor])
$formPackArray = Get-NativeDelegate $protocol "?formPackArray@eIMIPCClientBase@@IAE?AVQByteArray@@ABVQJsonObject@@@Z" ([type][EimIpcAbi+FormPackArray])

$json = '{"kind":"offline-probe","value":7}'
$data = [Text.Encoding]::UTF8.GetBytes($json)
$dataMemory = [Runtime.InteropServices.Marshal]::AllocHGlobal($data.Length)
$byteArray = [Runtime.InteropServices.Marshal]::AllocHGlobal(16)
$document = [Runtime.InteropServices.Marshal]::AllocHGlobal(16)
$jsonObject = [Runtime.InteropServices.Marshal]::AllocHGlobal(16)
try {
    [Runtime.InteropServices.Marshal]::Copy($data, 0, $dataMemory, $data.Length)
    foreach ($memory in ($byteArray, $document, $jsonObject)) {
        [Runtime.InteropServices.Marshal]::Copy([byte[]]::new(16), 0, $memory, 16)
    }
    $null = $byteArrayConstructor.Invoke($byteArray, $dataMemory, $data.Length)
    $null = $documentFromJson.Invoke($document, $byteArray, [IntPtr]::Zero)
    $null = $documentObject.Invoke($document, $jsonObject)

    $records = foreach ($clientAppId in 1..4) {
        $client = [Runtime.InteropServices.Marshal]::AllocHGlobal(256)
        $packed = [Runtime.InteropServices.Marshal]::AllocHGlobal(16)
        $clientConstructed = $false
        $packedConstructed = $false
        try {
            [Runtime.InteropServices.Marshal]::Copy([byte[]]::new(256), 0, $client, 256)
            [Runtime.InteropServices.Marshal]::Copy([byte[]]::new(16), 0, $packed, 16)
            $null = $clientConstructor.Invoke($client, $clientAppId, [IntPtr]::Zero)
            $clientConstructed = $true
            $null = $formPackArray.Invoke($client, $packed, $jsonObject)
            $packedConstructed = $true
            $size = $byteArraySize.Invoke($packed)
            if ($size -lt 1 -or $size -gt 4096) {
                throw "IPC packer returned an invalid length: $size"
            }
            $bytes = [byte[]]::new($size)
            [Runtime.InteropServices.Marshal]::Copy($byteArrayConstData.Invoke($packed), $bytes, 0, $size)
            [ordered]@{
                client_app_id = $clientAppId
                bytes = $size
                hex = [BitConverter]::ToString($bytes).Replace("-", "").ToLowerInvariant()
            }
        }
        finally {
            if ($packedConstructed) { $byteArrayDestructor.Invoke($packed) }
            if ($clientConstructed) { $clientDestructor.Invoke($client) }
            [Runtime.InteropServices.Marshal]::FreeHGlobal($packed)
            [Runtime.InteropServices.Marshal]::FreeHGlobal($client)
        }
    }

Assert-EimLoggedIn | Out-Null
    $summary = [ordered]@{
        json_bytes = $data.Length
        records = @($records)
    }
    Write-Output ("EIM_IPC_LAYOUT " + ($summary | ConvertTo-Json -Compress -Depth 5))
}
finally {
    $objectDestructor.Invoke($jsonObject)
    $documentDestructor.Invoke($document)
    $byteArrayDestructor.Invoke($byteArray)
    [Runtime.InteropServices.Marshal]::FreeHGlobal($jsonObject)
    [Runtime.InteropServices.Marshal]::FreeHGlobal($document)
    [Runtime.InteropServices.Marshal]::FreeHGlobal($byteArray)
    [Runtime.InteropServices.Marshal]::FreeHGlobal($dataMemory)
}
