param(
    [Parameter(Mandatory)][uri]$LatestUrl,
    [Parameter(Mandatory)][string]$OutDir
)
$ErrorActionPreference = 'Stop'
$feed = $LatestUrl.AbsoluteUri
if ($feed -cnotmatch '^https://api\.github\.com/repos/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+/releases/latest$' -and
    $feed -cnotmatch '^http://127\.0\.0\.1:[0-9]+/[A-Za-z0-9_./-]+$') {
    throw 'Use a public GitHub latest release API URL, or a loopback URL for a test build.'
}
$compiler = Join-Path $env:WINDIR 'Microsoft.NET/Framework64/v4.0.30319/csc.exe'
$outputPath = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($OutDir)
$out = [IO.Directory]::CreateDirectory($outputPath).FullName
$config = Join-Path ([IO.Path]::GetTempPath()) ("takeoff-feed-" + [guid]::NewGuid() + ".cs")
try {
    [IO.File]::WriteAllText($config, ('internal static class ReleaseSource { public const string Url = "' + $feed + '"; }'))
    & $compiler /nologo /optimize+ /target:winexe /platform:anycpu /codepage:65001 "/out:$out/TakeoffLauncher.exe" /r:System.Windows.Forms.dll /r:System.Web.Extensions.dll /r:System.IO.Compression.dll /r:System.IO.Compression.FileSystem.dll (Join-Path $PSScriptRoot 'Launcher.cs') $config
    if ($LASTEXITCODE -ne 0) { throw "Launcher compilation failed ($LASTEXITCODE)." }
} finally {
    if (Test-Path -LiteralPath $config) { Remove-Item -LiteralPath $config }
}
