param(
    [Parameter(Mandatory = $true)]
    [string]$RunDirectory,
    [ValidateSet('grinder', 'orb', 'grinder,orb')]
    [string]$Jobs = 'grinder,orb',
    [string]$Python = 'py'
)

$ErrorActionPreference = 'Stop'
$RepoRoot = Split-Path -Parent $PSScriptRoot
$env:PYTHONPATH = Join-Path $RepoRoot 'src'
& $Python -m mes_mnq.portfolio_research $RunDirectory --jobs $Jobs
exit $LASTEXITCODE
