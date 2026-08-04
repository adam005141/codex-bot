[CmdletBinding()]
param(
    [string]$HostName = '127.0.0.1',
    [ValidateRange(1, 65535)] [int]$Port = 4002,
    [ValidateRange(0, 2147483647)] [int]$ClientId = 920,
    [ValidateRange(1, 300)] [int]$TimeoutSeconds = 60,
    [ValidateRange(1, 730)] [int]$Days = 30,
    [string]$StartDate,
    [string]$EndDate,
    [ValidateRange(0, 30)] [int]$RollDays = 8,
    [string]$Symbols = 'MES,MNQ',
    [ValidateSet('cash_index', 'ibkr_rth')] [string]$SessionPolicy = 'cash_index',
    [ValidateRange(0, 60)] [double]$PaceSeconds = 0.5,
    [ValidateRange(1, 3)] [int]$MaxAttempts = 2,
    [ValidateRange(0, 300)] [double]$RetryBackoffSeconds = 15,
    [string]$Python = 'py',
    [string]$OutputRoot = 'artifacts\ibkr-historical'
)

$ErrorActionPreference = 'Stop'
$repoRoot = Split-Path -Parent $PSScriptRoot
$sourcePath = Join-Path $repoRoot 'src'
$outputPath = if ([IO.Path]::IsPathRooted($OutputRoot)) { $OutputRoot } else { Join-Path $repoRoot $OutputRoot }
$env:PYTHONPATH = if ($env:PYTHONPATH) { "$sourcePath;$env:PYTHONPATH" } else { $sourcePath }

$arguments = @(
    '-m', 'mes_mnq.ibkr_historical_collector',
    '--host', $HostName,
    '--port', $Port,
    '--client-id', $ClientId,
    '--timeout', $TimeoutSeconds,
    '--roll-days', $RollDays,
    '--symbols', $Symbols,
    '--session-policy', $SessionPolicy,
    '--pace-seconds', $PaceSeconds,
    '--max-attempts', $MaxAttempts,
    '--retry-backoff-seconds', $RetryBackoffSeconds,
    '--output-root', $outputPath
)

if ($StartDate) {
    $arguments += @('--start-date', $StartDate)
}
else {
    $arguments += @('--days', $Days)
}
if ($EndDate) {
    $arguments += @('--end-date', $EndDate)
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
