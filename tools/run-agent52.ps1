#requires -Version 5.0
<#
.SYNOPSIS
  Startet den V5.2-Agenten (agent52) mit dem Hermes-Interpreter, der den Agent-Stack bereitstellt.

.DESCRIPTION
  In einer normalen PowerShell zeigt "python" auf C:\Program Files\Python314\python.exe (Machine-PATH),
  das weder dotenv/openai noch den restlichen Hermes-Stack hat -> worker_error nach ~0.3 s.
  Dieses Skript liest den aktiven Hermes-Interpreter aus facts.json und setzt die Umgebung,
  die agent52 fuer den Worker erwartet.

.EXAMPLE
  .\run-agent52.ps1 -FrozenSha256 e81937...aa2a -Case S01 -Arm C -Port 8081 -Notebook
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$FrozenSha256,
    [Parameter(Mandatory = $true)][string]$Case,
    [Parameter(Mandatory = $true)][ValidateSet('A', 'B', 'C', 'D')][string]$Arm,
    [Parameter(Mandatory = $true)][ValidateSet(8081, 8082, 8083, 8084, 8086)][int]$Port,
    [string]$Repo = 'D:\Open-Webui\scientific-pdf-pipeline',
    [switch]$Notebook
)

$ErrorActionPreference = 'Stop'

if ($FrozenSha256 -notmatch '^[0-9a-f]{64}$') {
    throw "FrozenSha256 muss der volle 64-stellige Hex-Digest sein (kein Kuerzel, keine Auslassung): '$FrozenSha256'"
}

$facts = Get-ChildItem -Path (Join-Path $env:LOCALAPPDATA 'hermes\installs\*\facts.json') -ErrorAction SilentlyContinue |
    Sort-Object LastWriteTime -Descending |
    Select-Object -First 1
if (-not $facts) { throw 'Hermes facts.json nicht gefunden - Hermes-Installation pruefen.' }

$venv = (Get-Content -LiteralPath $facts.FullName -Raw | ConvertFrom-Json).packages.venv.environment
$python = Join-Path $venv 'Scripts\python.exe'
if (-not (Test-Path -LiteralPath $python)) { throw "Hermes-Interpreter fehlt: $python" }

$env:HERMES_DISABLE_LAZY_INSTALLS = '1'
$env:PYTHONPATH = (Join-Path $Repo 'src')

$argv = @('-B', '-m', 'sciencepdf.knowledge.core.agent52',
    '--frozen-sha256', $FrozenSha256,
    '--case', $Case,
    '--arm', $Arm,
    '--port', $Port)
if ($Notebook) { $argv += '--notebook' }

Push-Location $Repo
try {
    & $python @argv
    if ($LASTEXITCODE -ne 0) { throw "agent52 endete mit Exit-Code $LASTEXITCODE (Details: worker.log im Run-Verzeichnis)" }
}
finally {
    Pop-Location
}
