[CmdletBinding()]
param(
    [string]$HostName = '127.0.0.1',
    [ValidateRange(1, 65535)] [int]$Port = 4002,
    [ValidateRange(0, 2147483647)] [int]$ClientId = 918,
    [ValidateRange(1, 300)] [int]$TimeoutSeconds = 30,
    [string]$Python = 'py',
    [string]$Output = 'artifacts\ibkr-api-inventory.json'
)

$ErrorActionPreference = 'Stop'
$repoRoot = Split-Path -Parent $PSScriptRoot
$sourcePath = Join-Path $repoRoot 'src'
$outputPath = if ([IO.Path]::IsPathRooted($Output)) { $Output } else { Join-Path $repoRoot $Output }
$outputDirectory = Split-Path -Parent $outputPath

New-Item -ItemType Directory -Path $outputDirectory -Force | Out-Null
$env:PYTHONPATH = if ($env:PYTHONPATH) { "$sourcePath;$env:PYTHONPATH" } else { $sourcePath }

& $Python -m mes_mnq.ibkr_api_inventory `
    --host $HostName `
    --port $Port `
    --client-id $ClientId `
    --timeout $TimeoutSeconds `
    --output $outputPath

exit $LASTEXITCODE

