<#
.SYNOPSIS
  Call a Workbench NET API function (the local JSON-RPC that Bohemia's Blender tools use).

.DESCRIPTION
  Workbench listens on 127.0.0.1:5775 when its NET API is enabled. Wire format
  (from Arma Reforger Tools/Blender/.../extern/enfusion/workbench.py):
    send  int32 protocol version (1), then length-prefixed UTF-8 strings:
          client id, content type "JsonRPC", JSON body with "APIFunc" = function name
    recv  length-prefixed error code string ("Ok" on success), then a JSON body.
  Integers are 4-byte little-endian.

.EXAMPLE
  ./Invoke-Workbench.ps1 IsWorkbenchRunning
  ./Invoke-Workbench.ps1 BB_RunImport @{ BundleDir = 'C:/.../map-coastal-full' }
#>
param(
    [Parameter(Mandatory, Position = 0)] [string] $Function,
    [Parameter(Position = 1)] [hashtable] $Params = @{},
    [int] $Port = 5775,
    [string] $ClientId = 'BiomeBrain',
    [int] $TimeoutMs = 600000
)
$ErrorActionPreference = 'Stop'

function Send-Int([IO.Stream] $s, [int] $v) { $b = [BitConverter]::GetBytes($v); $s.Write($b, 0, 4) }
function Send-Str([IO.Stream] $s, [string] $v) { $b = [Text.Encoding]::UTF8.GetBytes($v); Send-Int $s $b.Length; $s.Write($b, 0, $b.Length) }
function Read-Exact([IO.Stream] $s, [int] $n) {
    $buf = New-Object byte[] $n; $got = 0
    while ($got -lt $n) { $r = $s.Read($buf, $got, $n - $got); if ($r -le 0) { throw "connection closed after $got of $n bytes" }; $got += $r }
    $buf
}
function Read-Str([IO.Stream] $s) { $n = [BitConverter]::ToInt32((Read-Exact $s 4), 0); [Text.Encoding]::UTF8.GetString((Read-Exact $s $n)) }

$body = @{} + $Params
$body['APIFunc'] = $Function
$client = New-Object Net.Sockets.TcpClient
try {
    $client.Connect('127.0.0.1', $Port)
} catch {
    throw "Cannot reach Workbench on 127.0.0.1:$Port. Is Workbench running with its NET API enabled? ($($_.Exception.Message))"
}
try {
    $client.ReceiveTimeout = $TimeoutMs
    $s = $client.GetStream()
    Send-Int $s 1
    Send-Str $s $ClientId
    Send-Str $s 'JsonRPC'
    Send-Str $s ($body | ConvertTo-Json -Compress -Depth 10)
    $code = Read-Str $s
    $content = Read-Str $s
    [pscustomobject]@{ ErrorCode = $code; Response = $content }
} finally {
    $client.Close()
}
