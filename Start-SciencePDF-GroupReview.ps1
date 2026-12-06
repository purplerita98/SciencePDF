# Start the current group review UI for one explicitly selected run copy.
[CmdletBinding(PositionalBinding = $false)]
param(
    [string]$Run,
    [ValidateRange(0, 65535)]
    [int]$Port = 18765
)

$ErrorActionPreference = 'Stop'

if ([string]::IsNullOrWhiteSpace($Run)) {
    throw 'Specify -Run explicitly: select your own run copy below ui-work. No run is selected automatically.'
}

$root = Join-Path -Path $PSScriptRoot -ChildPath 'ui-work'
$rootItem = Get-Item -LiteralPath $root -ErrorAction SilentlyContinue
if (-not $rootItem -or -not $rootItem.PSIsContainer -or
    ($rootItem.Attributes -band [System.IO.FileAttributes]::ReparsePoint)) {
    throw 'ui-work must be a local project directory, not a link.'
}

$runItem = Get-Item -LiteralPath $Run -ErrorAction SilentlyContinue
if (-not $runItem -or $runItem.PSProvider.Name -ne 'FileSystem' -or -not $runItem.PSIsContainer) {
    throw 'Run must be an existing directory. Specify your own run copy under ui-work.'
}
$prefix = $rootItem.FullName.TrimEnd('\', '/') + [System.IO.Path]::DirectorySeparatorChar
if (-not $runItem.FullName.StartsWith($prefix, [System.StringComparison]::OrdinalIgnoreCase)) {
    throw 'Run must be a child directory of project-local ui-work.'
}

# Refuse aliases in the run path rather than allowing a linked working copy.
for ($dir = $runItem; $dir.FullName.Length -ge $prefix.Length; $dir = $dir.Parent) {
    if ($dir.Attributes -band [System.IO.FileAttributes]::ReparsePoint) {
        throw 'Links and junctions in the run path are not supported.'
    }
}
if (-not (Test-Path -LiteralPath (Join-Path $runItem.FullName 'document.json') -PathType Leaf)) {
    throw 'Run is missing document.json.'
}

$python = Get-Command py.exe -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
if (-not $python) {
    throw 'The Windows Python launcher (py.exe) and Python 3.13 are required.'
}

$prevPyPath = $env:PYTHONPATH
$localSrc = Join-Path -Path $PSScriptRoot -ChildPath 'src'
Push-Location -LiteralPath $PSScriptRoot
try {
    if (Test-Path -LiteralPath $localSrc -PathType Container) {
        $env:PYTHONPATH = if ($prevPyPath) { "$localSrc$([System.IO.Path]::PathSeparator)$prevPyPath" } else { $localSrc }
    }
    # No browser, model server, automatic run discovery or outside-root override.
    & $python.Source -3.13 -X utf8 -B -m sciencepdf.pipeline.v4.review_ui $runItem.FullName --port $Port
    $status = $LASTEXITCODE
} finally {
    $env:PYTHONPATH = $prevPyPath
    Pop-Location
}
exit $status
