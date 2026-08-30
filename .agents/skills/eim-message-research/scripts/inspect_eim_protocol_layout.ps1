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

public static class EimProtocolAbi {
    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    public static extern bool SetDllDirectory(string path);

    [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    public static extern IntPtr LoadLibrary(string path);

    [DllImport("kernel32.dll", CharSet = CharSet.Ansi, SetLastError = true)]
    public static extern IntPtr GetProcAddress(IntPtr module, string name);

    [UnmanagedFunctionPointer(CallingConvention.ThisCall)]
    public delegate IntPtr Constructor(IntPtr self);

    [UnmanagedFunctionPointer(CallingConvention.ThisCall)]
    public delegate IntPtr ByteArrayConstructor(IntPtr self, IntPtr data, int size);

    [UnmanagedFunctionPointer(CallingConvention.Cdecl)]
    public delegate IntPtr DocumentFromJson(IntPtr result, IntPtr json, IntPtr error);

    [UnmanagedFunctionPointer(CallingConvention.ThisCall)]
    public delegate IntPtr DocumentObject(IntPtr self, IntPtr result);

    [UnmanagedFunctionPointer(CallingConvention.ThisCall)]
    public delegate void ParseJson(IntPtr self, IntPtr jsonObject);

    [UnmanagedFunctionPointer(CallingConvention.ThisCall)]
    public delegate void HostToNetwork(IntPtr self);

    [UnmanagedFunctionPointer(CallingConvention.ThisCall)]
    public delegate int Length(IntPtr self);

    [UnmanagedFunctionPointer(CallingConvention.ThisCall)]
    public delegate IntPtr HeadAddress(IntPtr self);

    [UnmanagedFunctionPointer(CallingConvention.ThisCall)]
    public delegate void Destructor(IntPtr self);
}
"@

function Get-NativeDelegate {
    param(
        [IntPtr]$Module,
        [string]$Name,
        [type]$Type
    )

    $address = [EimProtocolAbi]::GetProcAddress($Module, $Name)
    if ($address -eq [IntPtr]::Zero) {
        throw "Required export was not found: $Name"
    }
    return [Runtime.InteropServices.Marshal]::GetDelegateForFunctionPointer($address, $Type)
}

function Find-ByteSequence {
    param(
        [byte[]]$Haystack,
        [byte[]]$Needle
    )

    $offsets = [Collections.Generic.List[int]]::new()
    if ($Needle.Length -eq 0 -or $Needle.Length -gt $Haystack.Length) {
        return $offsets
    }
    for ($offset = 0; $offset -le $Haystack.Length - $Needle.Length; $offset++) {
        $match = $true
        for ($index = 0; $index -lt $Needle.Length; $index++) {
            if ($Haystack[$offset + $index] -ne $Needle[$index]) {
                $match = $false
                break
            }
        }
        if ($match) {
            $offsets.Add($offset)
        }
    }
    return $offsets
}

function Get-DifferenceRanges {
    param(
        [byte[]]$Left,
        [byte[]]$Right
    )

    $ranges = [Collections.Generic.List[string]]::new()
    $start = -1
    for ($index = 0; $index -lt $Left.Length; $index++) {
        $different = $Left[$index] -ne $Right[$index]
        if ($different -and $start -lt 0) {
            $start = $index
        }
        elseif (-not $different -and $start -ge 0) {
            $ranges.Add("$start-$($index - 1)")
            $start = -1
        }
    }
    if ($start -ge 0) {
        $ranges.Add("$start-$($Left.Length - 1)")
    }
    return $ranges
}

[EimProtocolAbi]::SetDllDirectory($AppPath) | Out-Null
$qt = [EimProtocolAbi]::LoadLibrary($qtPath)
$protocol = [EimProtocolAbi]::LoadLibrary($protocolPath)
if ($qt -eq [IntPtr]::Zero -or $protocol -eq [IntPtr]::Zero) {
    throw "Failed to load the local protocol libraries."
}

$byteArrayConstructor = Get-NativeDelegate $qt "??0QByteArray@@QAE@PBDH@Z" ([type][EimProtocolAbi+ByteArrayConstructor])
$byteArrayDestructor = Get-NativeDelegate $qt "??1QByteArray@@QAE@XZ" ([type][EimProtocolAbi+Destructor])
$documentFromJson = Get-NativeDelegate $qt "?fromJson@QJsonDocument@@SA?AV1@ABVQByteArray@@PAUQJsonParseError@@@Z" ([type][EimProtocolAbi+DocumentFromJson])
$documentObject = Get-NativeDelegate $qt "?object@QJsonDocument@@QBE?AVQJsonObject@@XZ" ([type][EimProtocolAbi+DocumentObject])
$documentDestructor = Get-NativeDelegate $qt "??1QJsonDocument@@QAE@XZ" ([type][EimProtocolAbi+Destructor])
$objectDestructor = Get-NativeDelegate $qt "??1QJsonObject@@QAE@XZ" ([type][EimProtocolAbi+Destructor])
$sendConstructor = Get-NativeDelegate $protocol "??0SENDMSG@@QAE@XZ" ([type][EimProtocolAbi+Constructor])
$sendParseJson = Get-NativeDelegate $protocol "?ParseJson@SENDMSG@@QAEXABVQJsonObject@@@Z" ([type][EimProtocolAbi+ParseJson])
$sendHostToNetwork = Get-NativeDelegate $protocol "?hton@SENDMSG@@QAEXXZ" ([type][EimProtocolAbi+HostToNetwork])
$sendLength = Get-NativeDelegate $protocol "?len@SENDMSG@@QAEHXZ" ([type][EimProtocolAbi+Length])
$sendHeadAddress = Get-NativeDelegate $protocol "?GetHeadAddr@SENDMSG@@QAEPADXZ" ([type][EimProtocolAbi+HeadAddress])
$loginConstructor = Get-NativeDelegate $protocol "??0_Login_v2@@QAE@XZ" ([type][EimProtocolAbi+Constructor])
$loginParseJson = Get-NativeDelegate $protocol "?ParseJson@_Login_v2@@QAEXABVQJsonObject@@@Z" ([type][EimProtocolAbi+ParseJson])
$loginHostToNetwork = Get-NativeDelegate $protocol "?hton@_Login_v2@@QAEXXZ" ([type][EimProtocolAbi+HostToNetwork])
$loginLength = Get-NativeDelegate $protocol "?len@_Login_v2@@QAEHXZ" ([type][EimProtocolAbi+Length])
$loginHeadAddress = Get-NativeDelegate $protocol "?GetHeadAddr@_Login_v2@@QAEPADXZ" ([type][EimProtocolAbi+HeadAddress])

function Get-SendMessageBytes {
    param(
        [hashtable]$JsonValue,
        [switch]$NetworkOrder
    )

    $json = ConvertTo-Json $JsonValue -Compress
    $data = [Text.Encoding]::UTF8.GetBytes($json)
    $dataMemory = [Runtime.InteropServices.Marshal]::AllocHGlobal($data.Length)
    $byteArray = [Runtime.InteropServices.Marshal]::AllocHGlobal(16)
    $document = [Runtime.InteropServices.Marshal]::AllocHGlobal(16)
    $jsonObject = [Runtime.InteropServices.Marshal]::AllocHGlobal(16)
    $sendMessage = [Runtime.InteropServices.Marshal]::AllocHGlobal(4096)
    try {
        [Runtime.InteropServices.Marshal]::Copy($data, 0, $dataMemory, $data.Length)
        foreach ($memory in ($byteArray, $document, $jsonObject)) {
            [Runtime.InteropServices.Marshal]::Copy([byte[]]::new(16), 0, $memory, 16)
        }
        [Runtime.InteropServices.Marshal]::Copy([byte[]]::new(4096), 0, $sendMessage, 4096)
        $null = $byteArrayConstructor.Invoke($byteArray, $dataMemory, $data.Length)
        $null = $documentFromJson.Invoke($document, $byteArray, [IntPtr]::Zero)
        $null = $documentObject.Invoke($document, $jsonObject)
        $null = $sendConstructor.Invoke($sendMessage)
        $sendParseJson.Invoke($sendMessage, $jsonObject)
        $length = $sendLength.Invoke($sendMessage)
        if ($length -lt 1 -or $length -gt 4096) {
            throw "SENDMSG returned an invalid length: $length"
        }
        if ($NetworkOrder) {
            $sendHostToNetwork.Invoke($sendMessage)
        }
        $bytes = [byte[]]::new($length)
        [Runtime.InteropServices.Marshal]::Copy($sendHeadAddress.Invoke($sendMessage), $bytes, 0, $length)
        Write-Output -NoEnumerate $bytes
    }
    finally {
        if ($jsonObject -ne [IntPtr]::Zero) { $objectDestructor.Invoke($jsonObject) }
        if ($document -ne [IntPtr]::Zero) { $documentDestructor.Invoke($document) }
        if ($byteArray -ne [IntPtr]::Zero) { $byteArrayDestructor.Invoke($byteArray) }
        [Runtime.InteropServices.Marshal]::FreeHGlobal($sendMessage)
        [Runtime.InteropServices.Marshal]::FreeHGlobal($jsonObject)
        [Runtime.InteropServices.Marshal]::FreeHGlobal($document)
        [Runtime.InteropServices.Marshal]::FreeHGlobal($byteArray)
        [Runtime.InteropServices.Marshal]::FreeHGlobal($dataMemory)
    }
}

function Get-LoginBytes {
    param(
        [hashtable]$JsonValue,
        [switch]$NetworkOrder
    )

    $json = ConvertTo-Json $JsonValue -Compress
    $data = [Text.Encoding]::UTF8.GetBytes($json)
    $dataMemory = [Runtime.InteropServices.Marshal]::AllocHGlobal($data.Length)
    $byteArray = [Runtime.InteropServices.Marshal]::AllocHGlobal(16)
    $document = [Runtime.InteropServices.Marshal]::AllocHGlobal(16)
    $jsonObject = [Runtime.InteropServices.Marshal]::AllocHGlobal(16)
    $login = [Runtime.InteropServices.Marshal]::AllocHGlobal(1024)
    try {
        [Runtime.InteropServices.Marshal]::Copy($data, 0, $dataMemory, $data.Length)
        foreach ($memory in ($byteArray, $document, $jsonObject)) {
            [Runtime.InteropServices.Marshal]::Copy([byte[]]::new(16), 0, $memory, 16)
        }
        [Runtime.InteropServices.Marshal]::Copy([byte[]]::new(1024), 0, $login, 1024)
        $null = $byteArrayConstructor.Invoke($byteArray, $dataMemory, $data.Length)
        $null = $documentFromJson.Invoke($document, $byteArray, [IntPtr]::Zero)
        $null = $documentObject.Invoke($document, $jsonObject)
        $null = $loginConstructor.Invoke($login)
        $loginParseJson.Invoke($login, $jsonObject)
        $length = $loginLength.Invoke($login)
        if ($length -lt 1 -or $length -gt 1024) {
            throw "_Login_v2 returned an invalid length: $length"
        }
        if ($NetworkOrder) {
            $loginHostToNetwork.Invoke($login)
        }
        $bytes = [byte[]]::new($length)
        [Runtime.InteropServices.Marshal]::Copy($loginHeadAddress.Invoke($login), $bytes, 0, $length)
        Write-Output -NoEnumerate $bytes
    }
    finally {
        if ($jsonObject -ne [IntPtr]::Zero) { $objectDestructor.Invoke($jsonObject) }
        if ($document -ne [IntPtr]::Zero) { $documentDestructor.Invoke($document) }
        if ($byteArray -ne [IntPtr]::Zero) { $byteArrayDestructor.Invoke($byteArray) }
        [Runtime.InteropServices.Marshal]::FreeHGlobal($login)
        [Runtime.InteropServices.Marshal]::FreeHGlobal($jsonObject)
        [Runtime.InteropServices.Marshal]::FreeHGlobal($document)
        [Runtime.InteropServices.Marshal]::FreeHGlobal($byteArray)
        [Runtime.InteropServices.Marshal]::FreeHGlobal($dataMemory)
    }
}

$numericFields = @(
    "dwSrcUserId", "dwDstUserId", "senderRoleType", "senderRoleId",
    "senderRoleID", "recverRoleType", "recverRoleId", "recverRoleID",
    "receiverRoleType", "receiverRoleId", "receiverRoleID", "dwMsgId", "clsGroup",
    "dwGroupTime", "cmsgType", "cofflineMsg", "creadcallReply",
    "dwSrcMsgId", "cbatchTotal", "cbatchSerial", "nofflineBatchTotal",
    "nofflineBatchSerial", "dwMsgLen", "dwSendTime", "seqId", "msgLimit",
    "msgID", "msgId", "senderID", "senderId", "recverID", "receiverID",
    "receiverId", "roleID", "roleId", "sid", "sessionID", "sessionId",
    "groupID", "groupId", "groupType", "groupTime", "offlineMsg",
    "readcallReply", "srcMsgID", "srcMsgId", "batchTotal", "batchSerial",
    "offlineBatchTotal", "offlineBatchSerial", "msgLen", "seqID", "seqId",
    "msgType", "sessionType", "msgTime", "sendTime"
)
$stringFields = @(
    "aszGroupId", "groupID", "groupId", "msgID", "msgId", "srcMsgID",
    "srcMsgId", "seqID", "seqId", "aszMsgContent", "msgContent",
    "msgcontent", "messageContent", "content", "sessionID"
)
$structuredFields = @(
    "aszMsgContent", "msgContent", "msgcontent", "messageContent", "content"
)
$baseline = Get-SendMessageBytes @{}
$recognized = [Collections.Generic.List[object]]::new()
$probeIndex = 0

foreach ($field in $numericFields) {
    $probeIndex++
    $value = 0x11220000 + $probeIndex
    $bytes = Get-SendMessageBytes @{ $field = $value }
    $ranges = Get-DifferenceRanges $baseline $bytes
    if ($ranges.Count -eq 0) {
        continue
    }
    $matches32 = Find-ByteSequence $bytes ([BitConverter]::GetBytes([int]$value))
    $matches64 = Find-ByteSequence $bytes ([BitConverter]::GetBytes([long]$value))
    $recognized.Add([ordered]@{
        field = $field
        kind = "number"
        difference_ranges = @($ranges)
        little_endian_32_offsets = @($matches32)
        little_endian_64_offsets = @($matches64)
    })
}

foreach ($field in $stringFields) {
    $probeIndex++
    $value = "probe-$field-$probeIndex"
    $bytes = Get-SendMessageBytes @{ $field = $value }
    $ranges = Get-DifferenceRanges $baseline $bytes
    if ($ranges.Count -eq 0) {
        continue
    }
    $matches = Find-ByteSequence $bytes ([Text.Encoding]::UTF8.GetBytes($value))
    $recognized.Add([ordered]@{
        field = $field
        kind = "string"
        difference_ranges = @($ranges)
        utf8_offsets = @($matches)
    })
}

foreach ($field in $structuredFields) {
    $probeIndex++
    $marker = "probe-$field-$probeIndex"
    $value = @([ordered]@{ content = $marker; msgUIName = "msgText" })
    $bytes = Get-SendMessageBytes @{ $field = $value }
    $ranges = Get-DifferenceRanges $baseline $bytes
    if ($ranges.Count -eq 0) {
        continue
    }
    $matches = Find-ByteSequence $bytes ([Text.Encoding]::UTF8.GetBytes($marker))
    $recognized.Add([ordered]@{
        field = $field
        kind = "message-array"
        difference_ranges = @($ranges)
        marker_offsets = @($matches)
    })
}

$messageMarker = [Text.Encoding]::UTF8.GetBytes("offline-message-probe")
$messageBytes = Get-SendMessageBytes @{
    aszMessage = [BitConverter]::ToString($messageMarker).Replace("-", "").ToLowerInvariant()
    msgLen = $messageMarker.Length
}
$messageRanges = Get-DifferenceRanges $baseline $messageBytes
$messageMatches = Find-ByteSequence $messageBytes $messageMarker
$recognized.Add([ordered]@{
    field = "aszMessage"
    kind = "hex-encoded-bytes"
    difference_ranges = @($messageRanges)
    decoded_byte_offsets = @($messageMatches)
})

function Get-NetworkFixture {
    param(
        [string]$ConversationType,
        [hashtable]$JsonValue
    )

    $hostBytes = Get-SendMessageBytes $JsonValue
    $networkBytes = Get-SendMessageBytes $JsonValue -NetworkOrder
    $messageLength = [BitConverter]::ToUInt16($hostBytes, 0x3c)
    $wireLength = 0x3e + $messageLength
    if ($wireLength -gt $networkBytes.Length) {
        throw "SENDMSG fixture returned an invalid wire length: $wireLength"
    }
    $wireBytes = $networkBytes[0..($wireLength - 1)]
    return [ordered]@{
        conversation_type = $ConversationType
        struct_bytes = $networkBytes.Length
        message_bytes = $messageLength
        wire_bytes = $wireLength
        network_hex = [BitConverter]::ToString($wireBytes).Replace("-", "").ToLowerInvariant()
    }
}

$fixtureMessage = [Text.Encoding]::UTF8.GetBytes("offline-fixture")
$commonFixture = @{
    senderID = 0x01020304
    senderRoleType = 1
    senderRoleID = 0x05060708
    recverRoleType = 1
    msgID = "72623859790382856"
    srcMsgID = "1230066625199609624"
    sendTime = 0x21222324
    msgType = 1
    msgLen = $fixtureMessage.Length
    aszMessage = [BitConverter]::ToString($fixtureMessage).Replace("-", "").ToLowerInvariant()
}
$personalFixture = $commonFixture.Clone()
$personalFixture.recverID = 0x11121314
$personalFixture.sessionType = 0
$groupFixture = $commonFixture.Clone()
$groupFixture.recverID = 0
$groupFixture.sessionType = 1
$groupFixture.sessionID = "1234567890123456789"

$loginBaseline = Get-LoginBytes @{}
$loginRecognized = [Collections.Generic.List[object]]::new()
$loginStringFields = @(
    "userCode", "ehomeToken", "virtualToken", "MACAddr", "appVersion", "deviceOs"
)
$loginProbeIndex = 0
foreach ($field in $loginStringFields) {
    $loginProbeIndex++
    $value = "probe-$field-$loginProbeIndex"
    $bytes = Get-LoginBytes @{ $field = $value }
    $loginRecognized.Add([ordered]@{
        field = $field
        kind = "string"
        difference_ranges = @(Get-DifferenceRanges $loginBaseline $bytes)
        utf8_offsets = @(Find-ByteSequence $bytes ([Text.Encoding]::UTF8.GetBytes($value)))
    })
}
$clientTypeValue = 0x11223344
$clientTypeBytes = Get-LoginBytes @{ cClientType = $clientTypeValue }
$clientTypeNetworkBytes = Get-LoginBytes @{ cClientType = $clientTypeValue } -NetworkOrder
$loginRecognized.Add([ordered]@{
    field = "cClientType"
    kind = "number"
    difference_ranges = @(Get-DifferenceRanges $loginBaseline $clientTypeBytes)
    host_little_endian_32_offsets = @(
        Find-ByteSequence $clientTypeBytes ([BitConverter]::GetBytes([int]$clientTypeValue))
    )
    network_big_endian_32_offsets = @(
        Find-ByteSequence $clientTypeNetworkBytes ([byte[]](0x11, 0x22, 0x33, 0x44))
    )
})

$summary = [ordered]@{
    sendmsg_length = $baseline.Length
    probed_fields = $numericFields.Count + $stringFields.Count + $structuredFields.Count + 1
    recognized_fields = @($recognized)
    network_fixtures = @(
        (Get-NetworkFixture "personal" $personalFixture),
        (Get-NetworkFixture "group" $groupFixture)
    )
    login_v2_length = $loginBaseline.Length
    login_v2_fields = @($loginRecognized)
}
Assert-EimLoggedIn | Out-Null
Write-Output ("EIM_PROTOCOL_LAYOUT " + ($summary | ConvertTo-Json -Compress -Depth 8))
