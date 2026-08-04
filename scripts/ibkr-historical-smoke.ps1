[CmdletBinding()]
param(
    [string]$HostName = '127.0.0.1',
    [ValidateRange(1, 65535)] [int]$Port = 4002,
    [ValidateRange(0, 2147483647)] [int]$ClientId = 919,
    [ValidateRange(1, 300)] [int]$TimeoutSeconds = 60,
    [string]$MesLocalSymbol = 'MESU6',
    [string]$MnqLocalSymbol = 'MNQU6',
    [string]$Python = 'py',
    [string]$Output
)

$ErrorActionPreference = 'Stop'
$repoRoot = Split-Path -Parent $PSScriptRoot
$sourcePath = Join-Path $repoRoot 'src'
$env:PYTHONPATH = if ($env:PYTHONPATH) { "$sourcePath;$env:PYTHONPATH" } else { $sourcePath }

$arguments = @(
    '-m', 'mes_mnq.ibkr_historical_smoke',
    '--host', $HostName,
    '--port', $Port,
    '--client-id', $ClientId,
    '--timeout', $TimeoutSeconds,
    '--mes-local-symbol', $MesLocalSymbol,
    '--mnq-local-symbol', $MnqLocalSymbol
)

if ($Output) {
    $outputPath = if ([IO.Path]::IsPathRooted($Output)) { $Output } else { Join-Path $repoRoot $Output }
    $arguments += @('--output', $outputPath)
}

Push-Location $repoRoot
try {
    & $Python @arguments
    $exitCode = $LASTEXITCODE
}
finally {
    Pop-Location
}

exit $exitCode
