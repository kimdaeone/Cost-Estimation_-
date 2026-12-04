param(
    [Parameter(Mandatory)][ValidatePattern('^[0-9]+\.[0-9]+\.[0-9]+$')][string]$Version,
    [Parameter(Mandatory)][string]$OutputDir
)
$ErrorActionPreference = 'Stop'
& python (Join-Path $PSScriptRoot 'package_app.py') --version $Version --output $OutputDir
if ($LASTEXITCODE) { exit $LASTEXITCODE }
