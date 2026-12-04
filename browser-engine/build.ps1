$ErrorActionPreference = 'Stop'
dotnet publish (Join-Path $PSScriptRoot 'BrowserEngine.csproj') -c Release
exit $LASTEXITCODE
