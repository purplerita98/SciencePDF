# Negative gates in a scratch project. Never launch a server or edit a real run.
[CmdletBinding()]
param()
$ErrorActionPreference = 'Stop'
$project = Split-Path -Parent $PSScriptRoot
$scriptName = 'New-SciencePDF-ReviewWorkcopy.ps1'
$launcher = Join-Path $project $scriptName
if (-not (Test-Path -LiteralPath $launcher -PathType Leaf)) { throw "Missing P2A workflow: $launcher" }
$scratch = Join-Path $env:LOCALAPPDATA 'hermes/cache/scratch'
$sandbox = (New-Item -ItemType Directory -Path (Join-Path $scratch ('review-copy-test-' + [guid]::NewGuid().ToString('N')))).FullName
Copy-Item -LiteralPath $launcher -Destination $sandbox
foreach ($pkg in @('sciencepdf_v4', 'sciencepdf_logic')) {
    $target = New-Item -ItemType Directory -Path (Join-Path $sandbox $pkg)
    Get-ChildItem -LiteralPath (Join-Path $project $pkg) -File -Filter '*.py' |
        Copy-Item -Destination $target.FullName
}
$testSource = (New-Item -ItemType Directory -Path (Join-Path $sandbox 'ui-work/manual-review-check')).FullName
[IO.File]::WriteAllText((Join-Path $testSource 'document.json'), '{"document_id":"0000000000000000"}')
$original = (Get-FileHash -LiteralPath (Join-Path $testSource 'document.json')).Hash
$knowledge = (New-Item -ItemType Directory -Path (Join-Path $sandbox 'knowledge-work')).FullName
[IO.File]::WriteAllText((Join-Path $knowledge 'verified-knowledge-manual-pilot-fixed.sqlite'), 'not opened by this workflow')
$collision = (New-Item -ItemType Directory -Path (Join-Path $sandbox 'ui-work/review-workcopy-p2a-existing')).FullName
$sentinel = Join-Path $collision 'keep.txt'
[IO.File]::WriteAllText($sentinel, 'do not overwrite')
$child = Join-Path $sandbox $scriptName

function Reject([string]$Name, [string]$Pattern) {
    # Capture native stderr without PowerShell 5.1 rethrowing its ErrorRecords.
    $ErrorActionPreference = 'Continue'
    $result = & powershell.exe -NoProfile -NonInteractive -ExecutionPolicy RemoteSigned -File $child -Name $Name 2>&1
    if ($LASTEXITCODE -eq 0 -or ($result | Out-String) -notmatch $Pattern) {
        throw "Expected rejection ($Pattern) for $Name. Output: $result"
    }
    Write-Output "PASS: $Pattern"
}

Reject 'review-workcopy-p2a-existing' 'already exists'
Reject '..\manual-review-check' 'review-workcopy-p2a-'
Reject 'review-workcopy-p2a-empty' 'pilot content pin mismatch'
if (Test-Path -LiteralPath (Join-Path $sandbox 'ui-work/review-workcopy-p2a-empty')) { throw 'Invalid source was published' }
if ((Get-FileHash -LiteralPath (Join-Path $testSource 'document.json')).Hash -ne $original -or
    [IO.File]::ReadAllText($sentinel) -cne 'do not overwrite') { throw 'Existing files changed' }
Write-Output 'PASS: no publish on validation failure; source and existing destination unchanged'

# A junction inside the source must be detected without traversing it.
$outside = (New-Item -ItemType Directory -Path (Join-Path $sandbox 'outside-source')).FullName
$alias = Join-Path $testSource 'junction'
$null = New-Item -ItemType Junction -Path $alias -Target $outside
Reject 'review-workcopy-p2a-junction' 'Reparse point refused'
if (Test-Path -LiteralPath (Join-Path $sandbox 'ui-work/review-workcopy-p2a-junction')) { throw 'Linked source was published' }
