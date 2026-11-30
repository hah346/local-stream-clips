[CmdletBinding()]
param(
    [string]$Destination = (Join-Path $PSScriptRoot 'studio'),
    [switch]$Install
)

$ErrorActionPreference = 'Stop'
$upstream = 'https://github.com/gmaker/tiktok-video-publisher.git'
$revision = '9b8f0e4531a56d8714ed76c95822d67df4fbef6c'
$patch = Join-Path $PSScriptRoot 'studio-integration/studio.patch'
$destinationPath = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($Destination)

function Invoke-Git {
    & git @args
    if ($LASTEXITCODE -ne 0) {
        throw "Git failed (exit $LASTEXITCODE)."
    }
}

if (-not (Test-Path -LiteralPath $destinationPath)) {
    Invoke-Git clone --no-checkout -- $upstream $destinationPath
    Invoke-Git -C $destinationPath checkout --detach $revision
}

$repoRoot = [string](Invoke-Git -C $destinationPath rev-parse --show-toplevel)
if ([IO.Path]::GetFullPath($repoRoot) -ne [IO.Path]::GetFullPath($destinationPath)) {
    throw 'The destination must be a separate checkout of the upstream repository.'
}
$head = [string](Invoke-Git -C $destinationPath rev-parse HEAD)
if ($head -ne $revision) {
    throw 'The destination is on a different commit. Choose an empty path with -Destination.'
}

& git -C $destinationPath apply --reverse --check $patch 2>$null
if ($LASTEXITCODE -ne 0) {
    Invoke-Git -C $destinationPath apply --check $patch
    Invoke-Git -C $destinationPath apply $patch
}

Write-Host "Studio prepared at $destinationPath"
if ($Install) {
    Push-Location -LiteralPath $destinationPath
    try {
        & .\install.bat
        if ($LASTEXITCODE -ne 0) { throw "Studio setup failed (exit $LASTEXITCODE)." }
    } finally {
        Pop-Location
    }
} else {
    Write-Host 'Run install.bat once, then run.bat to open the Studio.'
}
