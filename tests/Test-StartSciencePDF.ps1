# Real-process tests for Start-SciencePDF.ps1 (work package D, H3.2).
# Uses only ports 18790-18799 and a throwaway fixture copy of the launcher workspace
# in the temp directory. Never touches port 18768 or any foreign process.
[CmdletBinding()]
param([switch]$KeepFixture)

$ErrorActionPreference = 'Stop'

$ProjectRoot = Split-Path -Parent $PSScriptRoot
$LauncherSource = Join-Path $ProjectRoot 'Start-SciencePDF.ps1'
$TestPortRange = 18790..18799
$script:Failures = 0
$script:PortCursor = 0
$script:UsedPorts = New-Object System.Collections.ArrayList
$script:LauncherProcs = New-Object System.Collections.ArrayList
$script:ForeignPids = New-Object System.Collections.ArrayList
$script:StubPids = New-Object System.Collections.ArrayList
$script:FixtureRoot = $null

function Get-ListenerOwners {
    param([int]$TargetPort)
    $items = @(Get-NetTCPConnection -LocalPort $TargetPort -State Listen -ErrorAction SilentlyContinue)
    if ($items.Count -eq 0) { return @() }
    # IPv4 and IPv6 binds of the same socket yield two rows with one OwningProcess.
    return @($items | Select-Object -ExpandProperty OwningProcess | Sort-Object -Unique)
}

function Get-ListenerPid {
    param([int]$TargetPort)
    $owners = @(Get-ListenerOwners -TargetPort $TargetPort)
    if ($owners.Count -eq 0) { return $null }
    if ($owners.Count -gt 1) { throw "Mehrdeutige Listener auf Port $TargetPort (PIDs: $($owners -join ', '))" }
    return [int]$owners[0]
}

function Test-PortFree {
    param([int]$TargetPort)
    return (@(Get-ListenerOwners -TargetPort $TargetPort).Count -eq 0)
}

function Wait-ForPort {
    param([int]$TargetPort, [int]$Seconds = 40)
    $deadline = (Get-Date).AddSeconds($Seconds)
    while ((Get-Date) -lt $deadline) {
        if (Get-ListenerPid -TargetPort $TargetPort) { return $true }
        Start-Sleep -Milliseconds 200
    }
    return $false
}

function Wait-ForPortFree {
    param([int]$TargetPort, [int]$Seconds = 25)
    $deadline = (Get-Date).AddSeconds($Seconds)
    while ((Get-Date) -lt $deadline) {
        if (Test-PortFree -TargetPort $TargetPort) { return $true }
        Start-Sleep -Milliseconds 200
    }
    return $false
}

function Get-ProcessInfo {
    param([int]$TargetPid)
    if ($TargetPid -le 0) { return $null }
    return Get-CimInstance Win32_Process -Filter "ProcessId=$TargetPid" -ErrorAction SilentlyContinue
}

# A process counts as a fixture SciencePDF instance only with a python/py image
# and the q2f module on its command line.
function Test-FixtureInstance {
    param([int]$TargetPid, [int]$Attempts = 4)
    if ($TargetPid -le 0) { return $false }
    for ($attempt = 0; $attempt -lt $Attempts; $attempt++) {
        $info = Get-ProcessInfo -TargetPid $TargetPid
        if (-not $info) { return $false }
        if (-not [string]::IsNullOrWhiteSpace([string]$info.CommandLine)) { break }
        Start-Sleep -Milliseconds 150
    }
    if (-not $info) { return $false }
    if ($info.Name -notmatch '^(python[0-9]*|py)(w)?\.exe$') { return $false }
    if ($info.CommandLine -notmatch '-m\s+sciencepdf\.pipeline\.v4\.q2f(\s|$)') { return $false }
    return $true
}

function New-TestPort {
    $count = $TestPortRange.Count
    for ($offset = 0; $offset -lt $count; $offset++) {
        $index = ($script:PortCursor + $offset) % $count
        $port = [int]$TestPortRange[$index]
        if ($port -eq 18768 -or $port -lt 18790 -or $port -gt 18799) {
            throw "Unzulaessiger Testport $port"
        }
        if (Test-PortFree -TargetPort $port) {
            $script:PortCursor = ($index + 1) % $count
            if (-not $script:UsedPorts.Contains($port)) { [void]$script:UsedPorts.Add($port) }
            return $port
        }
    }
    throw 'Kein freier Testport in 18790-18799'
}

# Frees a test port again: stops only processes this test created (registered stub /
# foreign PIDs or a verified q2f fixture instance on a test port).
function Release-TestPort {
    param([int]$TargetPort)
    foreach ($owner in @(Get-ListenerOwners -TargetPort $TargetPort)) {
        $info = Get-ProcessInfo -TargetPid $owner
        if (-not $info) { continue }
        $registered = ($script:ForeignPids -contains $owner) -or ($script:StubPids -contains $owner)
        $verifiedQ2f = ($info.CommandLine -match '-m\s+sciencepdf\.pipeline\.v4\.q2f(\s|$)') -and ($info.Name -match '^(python[0-9]*|py)(w)?\.exe$')
        if ($registered -or $verifiedQ2f) {
            Stop-Process -Id $owner -Force -ErrorAction SilentlyContinue
        }
    }
    [void](Wait-ForPortFree -TargetPort $TargetPort -Seconds 15)
}

function ConvertTo-ArgToken {
    param([string]$Value)
    if ($Value -notmatch '[\s"]') { return $Value }
    $escaped = $Value -replace '(\\*)"', '$1$1\"'
    $escaped = $escaped -replace '(\\+)$', '$1$1'
    return '"' + $escaped + '"'
}

function Invoke-Launcher {
    param([int]$TargetPort, [string[]]$Extra = @(), [int]$TimeoutSeconds = 90, [string]$ScriptPath = $script:FixtureLauncher)
    $arguments = @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', $ScriptPath,
                   '-Port', "$TargetPort") + $Extra
    $psi = New-Object System.Diagnostics.ProcessStartInfo
    $psi.FileName = 'powershell.exe'
    $psi.Arguments = (($arguments | ForEach-Object { ConvertTo-ArgToken ([string]$_) }) -join ' ')
    $psi.UseShellExecute = $false
    $psi.CreateNoWindow = $true
    $psi.RedirectStandardOutput = $true
    $psi.RedirectStandardError = $true
    $psi.WorkingDirectory = $script:FixtureRoot
    $proc = [System.Diagnostics.Process]::Start($psi)
    $outTask = $proc.StandardOutput.ReadToEndAsync()
    $errTask = $proc.StandardError.ReadToEndAsync()
    $finished = $proc.WaitForExit($TimeoutSeconds * 1000)
    if (-not $finished) {
        # The launcher hung (e.g. old version started a server instead of refusing).
        # Kill only the launcher process we created, then stop a verified fixture
        # instance it may have left on this test port so the pipes get released.
        try { $proc.Kill() } catch { }
        [void]$proc.WaitForExit(5000)
        foreach ($owner in @(Get-ListenerOwners -TargetPort $TargetPort)) {
            if (Test-FixtureInstance -TargetPid $owner) {
                Stop-Process -Id $owner -Force -ErrorAction SilentlyContinue
            }
        }
        [void](Wait-ForPortFree -TargetPort $TargetPort -Seconds 15)
    }
    $text = ''
    foreach ($task in @($outTask, $errTask)) {
        if ($task.Wait(10000)) { $text += $task.Result }
        else { $text += "[Ausgabe nicht lesbar: Kindprozess hielt die Pipe]" }
    }
    if (-not $finished) { $text += "`n[TIMEOUT nach $TimeoutSeconds s]" }
    $code = if ($finished) { $proc.ExitCode } else { -1 }
    return [pscustomobject]@{ ExitCode = $code; Output = $text; TimedOut = (-not $finished) }
}

function Start-LauncherBackground {
    param([int]$TargetPort, [string[]]$Extra = @())
    $tag = [guid]::NewGuid().ToString('N')
    $stdout = Join-Path $script:FixtureRoot "launcher-$TargetPort-$tag.log"
    $stderr = Join-Path $script:FixtureRoot "launcher-$TargetPort-$tag.err.log"
    $arguments = @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', $script:FixtureLauncher,
                   '-Port', "$TargetPort") + $Extra
    $proc = Start-Process -FilePath 'powershell.exe' -ArgumentList $arguments -PassThru `
        -WindowStyle Hidden -RedirectStandardOutput $stdout -RedirectStandardError $stderr
    [void]$script:LauncherProcs.Add($proc)
    return [pscustomobject]@{ Process = $proc; StdOut = $stdout; StdErr = $stderr }
}

function Start-ForeignHttpServer {
    param([int]$TargetPort)
    $tag = [guid]::NewGuid().ToString('N')
    $stdout = Join-Path $script:FixtureRoot "foreign-$TargetPort-$tag.log"
    $stderr = Join-Path $script:FixtureRoot "foreign-$TargetPort-$tag.err.log"
    $proc = Start-Process -FilePath 'py.exe' -ArgumentList @('-3.13', '-m', 'http.server', "$TargetPort") `
        -WorkingDirectory $script:FixtureRoot -PassThru -WindowStyle Hidden `
        -RedirectStandardOutput $stdout -RedirectStandardError $stderr
    [void]$script:LauncherProcs.Add($proc)
    if (-not (Wait-ForPort -TargetPort $TargetPort -Seconds 20)) {
        throw "Fremdlistener auf Port $TargetPort wurde nicht bereit"
    }
    $listener = Get-ListenerPid -TargetPort $TargetPort
    [void]$script:ForeignPids.Add($listener)
    return [pscustomobject]@{ LauncherPid = $proc.Id; ListenerPid = $listener }
}

function Read-LogText {
    param([string]$Path)
    if (-not $Path) { return '' }
    if (-not (Test-Path -LiteralPath $Path)) { return '' }
    try { return (Get-Content -LiteralPath $Path -Raw -ErrorAction Stop) } catch { return '' }
}

# Invokes the launcher with stdin redirected from an empty file: a real
# non-interactive caller without the -NonInteractive switch.
function Invoke-LauncherClosedStdin {
    param([int]$TargetPort, [string[]]$Extra = @(), [int]$TimeoutSeconds = 90)
    $tag = [guid]::NewGuid().ToString('N')
    $empty = Join-Path $script:FixtureRoot "empty-stdin-$tag.txt"
    Set-Content -LiteralPath $empty -Value '' -Encoding Ascii
    $stdout = Join-Path $script:FixtureRoot "closed-stdin-$tag.log"
    $stderr = Join-Path $script:FixtureRoot "closed-stdin-$tag.err.log"
    $arguments = @('-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', $script:FixtureLauncher,
                   '-Port', "$TargetPort") + $Extra
    $proc = Start-Process -FilePath 'powershell.exe' -ArgumentList $arguments -PassThru `
        -WindowStyle Hidden -RedirectStandardInput $empty `
        -RedirectStandardOutput $stdout -RedirectStandardError $stderr
    [void]$script:LauncherProcs.Add($proc)
    $null = $proc.Handle
    $finished = $proc.WaitForExit($TimeoutSeconds * 1000)
    if (-not $finished) {
        try { $proc.Kill() } catch { }
        [void]$proc.WaitForExit(5000)
        foreach ($owner in @(Get-ListenerOwners -TargetPort $TargetPort)) {
            if (Test-FixtureInstance -TargetPid $owner) { Stop-Process -Id $owner -Force -ErrorAction SilentlyContinue }
        }
    }
    $text = (Read-LogText $stdout) + (Read-LogText $stderr)
    if (-not $finished) { $text += "`n[TIMEOUT nach $TimeoutSeconds s]" }
    $code = if ($finished) { $proc.ExitCode } else { -1 }
    return [pscustomobject]@{ ExitCode = $code; Output = $text; TimedOut = (-not $finished) }
}

# Stub "sciencepdf.pipeline.v4.q2f" instance: a real listener whose command line carries the
# q2f module, but optionally no --port or a wrong --port (B2 regression cases).
function Start-StubInstance {
    param([int]$TargetPort, [string[]]$Extra = @())
    $previous = $env:PDF_STUB_PORT
    $env:PDF_STUB_PORT = "$TargetPort"
    try {
        $tag = [guid]::NewGuid().ToString('N')
        $stdout = Join-Path $script:FixtureRoot "stub-$TargetPort-$tag.log"
        $stderr = Join-Path $script:FixtureRoot "stub-$TargetPort-$tag.err.log"
        $arguments = @('-3.13', '-m', 'sciencepdf.pipeline.v4.q2f') + $Extra
        $proc = Start-Process -FilePath 'py.exe' -ArgumentList $arguments `
            -WorkingDirectory (Join-Path $script:FixtureRoot 'stub') -PassThru -WindowStyle Hidden `
            -RedirectStandardOutput $stdout -RedirectStandardError $stderr
    } finally {
        $env:PDF_STUB_PORT = $previous
    }
    [void]$script:LauncherProcs.Add($proc)
    if (-not (Wait-ForPort -TargetPort $TargetPort -Seconds 20)) {
        throw "Stub-Instanz auf Port $TargetPort wurde nicht bereit: " + (Read-LogText $stdout) + (Read-LogText $stderr)
    }
    $listener = Get-ListenerPid -TargetPort $TargetPort
    [void]$script:StubPids.Add($listener)
    return [pscustomobject]@{ LauncherPid = $proc.Id; ListenerPid = $listener }
}

function Assert-Case {
    param([string]$Name, [bool]$Condition, [string]$Detail = '')
    if ($Condition) {
        Write-Output "PASS $Name"
    } else {
        Write-Output "FAIL $Name :: $Detail"
        $script:Failures++
    }
}

if (-not (Test-Path -LiteralPath $LauncherSource -PathType Leaf)) {
    Write-Output "FAIL setup :: $LauncherSource fehlt"
    exit 1
}

$script:FixtureRoot = Join-Path ([IO.Path]::GetTempPath()) ("sciencepdf-start-test-" + [guid]::NewGuid().ToString('N'))
$FixtureLauncher = Join-Path $script:FixtureRoot 'Start-SciencePDF.ps1'
$script:FixtureLauncher = $FixtureLauncher

try {
    New-Item -ItemType Directory -Path $script:FixtureRoot -Force | Out-Null
    foreach ($package in @('sciencepdf')) {
        $source = Join-Path (Join-Path $ProjectRoot 'src') $package
        if (-not (Test-Path -LiteralPath $source)) { throw "Fixture-Quelle fehlt: $source" }
        Copy-Item -LiteralPath $source -Destination $script:FixtureRoot -Recurse -Force
    }
    New-Item -ItemType Directory -Path (Join-Path $script:FixtureRoot 'pepper_pilot') -Force | Out-Null
    Copy-Item -Path (Join-Path $ProjectRoot 'pepper_pilot\*.py') `
        -Destination (Join-Path $script:FixtureRoot 'pepper_pilot') -Force
    Copy-Item -LiteralPath $LauncherSource -Destination $FixtureLauncher -Force

    # Stub package: a listener whose command line is "python -m sciencepdf.pipeline.v4.q2f"
    # (optionally with --port) but which binds the port from PDF_STUB_PORT.
    $stubRoot = Join-Path $script:FixtureRoot 'stub'
    New-Item -ItemType Directory -Path (Join-Path $stubRoot 'sciencepdf\pipeline\v4') -Force | Out-Null
    Set-Content -LiteralPath (Join-Path $stubRoot 'sciencepdf\__init__.py') -Value '' -Encoding Ascii
    Set-Content -LiteralPath (Join-Path $stubRoot 'sciencepdf\pipeline\__init__.py') -Value '' -Encoding Ascii
    Set-Content -LiteralPath (Join-Path $stubRoot 'sciencepdf\pipeline\v4\__init__.py') -Value '' -Encoding Ascii
    $stubSource = @'
import os
import http.server


class Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.send_header('Content-Length', '2')
        self.end_headers()
        self.wfile.write(b'ok')

    def log_message(self, *args):
        pass


http.server.HTTPServer(('127.0.0.1', int(os.environ['PDF_STUB_PORT'])), Handler).serve_forever()
'@
    Set-Content -LiteralPath (Join-Path $stubRoot 'sciencepdf\pipeline\v4\q2f.py') -Value $stubSource -Encoding Ascii

    # Crash fixture: real launcher copy plus a q2f module that binds the port and
    # then exits with code 3 (P3: launcher must still end with 6 and name the code).
    $crashRoot = Join-Path $script:FixtureRoot 'crashwork'
    New-Item -ItemType Directory -Path (Join-Path $crashRoot 'sciencepdf\pipeline\v4') -Force | Out-Null
    Set-Content -LiteralPath (Join-Path $crashRoot 'sciencepdf\__init__.py') -Value '' -Encoding Ascii
    Set-Content -LiteralPath (Join-Path $crashRoot 'sciencepdf\pipeline\__init__.py') -Value '' -Encoding Ascii
    Set-Content -LiteralPath (Join-Path $crashRoot 'sciencepdf\pipeline\v4\__init__.py') -Value '' -Encoding Ascii
    Copy-Item -LiteralPath $LauncherSource -Destination (Join-Path $crashRoot 'Start-SciencePDF.ps1') -Force
    $crashSource = @'
import os
import sys
import time
import http.server


class Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.send_header('Content-Length', '2')
        self.end_headers()
        self.wfile.write(b'ok')

    def log_message(self, *args):
        pass


srv = http.server.HTTPServer(('127.0.0.1', int(os.environ['PDF_CRASH_PORT'])), Handler)
time.sleep(3)
sys.exit(3)
'@
    Set-Content -LiteralPath (Join-Path $crashRoot 'sciencepdf\pipeline\v4\q2f.py') -Value $crashSource -Encoding Ascii

    Write-Output 'RUN case-a'
    # (a) -Status without any instance -> exit 3
    $portA = New-TestPort
    $a = Invoke-Launcher -TargetPort $portA -Extra @('-Status')
    Assert-Case -Name 'case-a' -Condition (
        $a.ExitCode -eq 3 -and $a.Output -match 'Keine SciencePDF-Instanz'
    ) -Detail ("exit=" + $a.ExitCode + " out=" + ($a.Output -replace '\s+', ' '))

    Write-Output 'RUN case-b'
    # (b) start own instance -> -Status reports PID and command line, exit 0
    $portB = New-TestPort
    $bgB = Start-LauncherBackground -TargetPort $portB -Extra @('-NoBrowser')
    $upB = Wait-ForPort -TargetPort $portB -Seconds 45
    $pidB = Get-ListenerPid -TargetPort $portB
    if (-not $upB) {
        Assert-Case -Name 'case-b' -Condition $false -Detail ("Instanz nicht bereit; log=" + (Read-LogText $bgB.StdOut) + (Read-LogText $bgB.StdErr))
    } else {
        $infoB = Get-ProcessInfo -TargetPid $pidB
        $statusB = Invoke-Launcher -TargetPort $portB -Extra @('-Status')
        $okB = $statusB.ExitCode -eq 0 -and
               $statusB.Output -match ("PID\s*:\s*" + $pidB) -and
               $statusB.Output -match 'sciencepdf\.pipeline\.v4\.q2f' -and
               $statusB.Output -match ("Port\s*:\s*" + $portB) -and
               $statusB.Output -match 'Startzeit\s*:\s*\S' -and
               (Test-FixtureInstance -TargetPid $pidB)
        Assert-Case -Name 'case-b' -Condition $okB -Detail ("pid=" + $pidB + " name=" + $infoB.Name + " exit=" + $statusB.ExitCode + " out=" + ($statusB.Output -replace '\s+', ' '))
    }

    Write-Output 'RUN case-c'
    # (c) standard start with own instance running -> exit 0, same PID, no second process
    $c = Invoke-Launcher -TargetPort $portB -Extra @('-NoBrowser')
    $pidC = Get-ListenerPid -TargetPort $portB
    $listenersC = @(Get-NetTCPConnection -LocalPort $portB -State Listen -ErrorAction SilentlyContinue).Count
    Assert-Case -Name 'case-c' -Condition (
        $c.ExitCode -eq 0 -and $c.Output -match ('laeuft bereits \(PID ' + $pidB + '\)') -and
        $pidC -eq $pidB -and $listenersC -eq 1
    ) -Detail ("exit=" + $c.ExitCode + " pidBefore=" + $pidB + " pidAfter=" + $pidC + " listeners=" + $listenersC)

    Write-Output 'RUN case-d'
    # (d) -Restart -Force -> old PID gone, new PID listens again
    $bgD = Start-LauncherBackground -TargetPort $portB -Extra @('-Restart', '-Force', '-NoBrowser')
    $deadline = (Get-Date).AddSeconds(60)
    $pidD = $null
    while ((Get-Date) -lt $deadline) {
        $candidate = Get-ListenerPid -TargetPort $portB
        if ($candidate -and $candidate -ne $pidB) { $pidD = $candidate; break }
        if ($bgD.Process.HasExited) { break }
        Start-Sleep -Milliseconds 250
    }
    $portBusyAfterRestart = $null -ne (Get-ListenerPid -TargetPort $portB)
    $oldGone = -not (Get-ProcessInfo -TargetPid $pidB)
    if ($pidD) {
        if (Test-FixtureInstance -TargetPid $pidD) { Stop-Process -Id $pidD -Force -ErrorAction SilentlyContinue }
        [void](Wait-ForPortFree -TargetPort $portB -Seconds 20)
    }
    $bgD.Process.WaitForExit(20000) | Out-Null
    $logD = (Read-LogText $bgD.StdOut) + (Read-LogText $bgD.StdErr)
    Assert-Case -Name 'case-d' -Condition (
        $pidD -and $pidD -ne $pidB -and $oldGone -and $portBusyAfterRestart -and
        $logD -match 'neu gestartet'
    ) -Detail ("old=" + $pidB + " new=" + $pidD + " oldGone=" + $oldGone + " busy=" + $portBusyAfterRestart + " log=" + ($logD -replace '\s+', ' '))

    Write-Output 'RUN case-e'
    # (e) foreign listener + -Restart -Force -> refusal, foreign PID and start time unchanged
    $portE = New-TestPort
    $foreignE = Start-ForeignHttpServer -TargetPort $portE
    $beforeE = Get-ProcessInfo -TargetPid $foreignE.ListenerPid
    $e = Invoke-Launcher -TargetPort $portE -Extra @('-Restart', '-Force', '-NoBrowser') -TimeoutSeconds 30
    $afterE = Get-ProcessInfo -TargetPid $foreignE.ListenerPid
    $ownersE = @(Get-ListenerOwners -TargetPort $portE)
    $listenerE = if ($ownersE.Count -eq 1) { $ownersE[0] } else { ($ownersE -join ',') }
    Assert-Case -Name 'case-e' -Condition (
        $e.ExitCode -ne 0 -and $e.Output -match 'Fremdprozess' -and
        $null -ne $afterE -and $ownersE.Count -eq 1 -and $ownersE[0] -eq $foreignE.ListenerPid -and
        $afterE.CreationDate -eq $beforeE.CreationDate
    ) -Detail ("exit=" + $e.ExitCode + " foreignBefore=" + $foreignE.ListenerPid + " foreignAfter=" + $listenerE + " sameStart=" + ($afterE.CreationDate -eq $beforeE.CreationDate) + " out=" + ($e.Output -replace '\s+', ' '))

    Release-TestPort -TargetPort $portE
    Write-Output 'RUN case-f'
    # (f) occupied port, plain start -> explicit failure, foreign process untouched
    $portF = New-TestPort
    $foreignF = Start-ForeignHttpServer -TargetPort $portF
    $beforeF = Get-ProcessInfo -TargetPid $foreignF.ListenerPid
    $f = Invoke-Launcher -TargetPort $portF -Extra @('-NoBrowser') -TimeoutSeconds 30
    $afterF = Get-ProcessInfo -TargetPid $foreignF.ListenerPid
    $ownersF = @(Get-ListenerOwners -TargetPort $portF)
    $listenerF = if ($ownersF.Count -eq 1) { $ownersF[0] } else { ($ownersF -join ',') }
    Assert-Case -Name 'case-f' -Condition (
        $f.ExitCode -ne 0 -and $f.ExitCode -ne 3 -and $f.Output -match 'Fremdprozess' -and
        $null -ne $afterF -and $ownersF.Count -eq 1 -and $ownersF[0] -eq $foreignF.ListenerPid -and
        $afterF.CreationDate -eq $beforeF.CreationDate
    ) -Detail ("exit=" + $f.ExitCode + " foreignBefore=" + $foreignF.ListenerPid + " foreignAfter=" + $listenerF + " out=" + ($f.Output -replace '\s+', ' '))

    Release-TestPort -TargetPort $portF

    Write-Output 'RUN case-g'
    # (g) -Restart without -Force in non-interactive mode -> exit 4, instance keeps running
    $portG = New-TestPort
    $bgG = Start-LauncherBackground -TargetPort $portG -Extra @('-NoBrowser')
    $upG = Wait-ForPort -TargetPort $portG -Seconds 45
    $pidG = Get-ListenerPid -TargetPort $portG
    if (-not $upG) {
        Assert-Case -Name 'case-g' -Condition $false -Detail ('Instanz nicht bereit; log=' + (Read-LogText $bgG.StdOut) + (Read-LogText $bgG.StdErr))
    } else {
        $infoG = Get-ProcessInfo -TargetPid $pidG
        $g = Invoke-Launcher -TargetPort $portG -Extra @('-Restart', '-NonInteractive')
        $afterG = Get-ProcessInfo -TargetPid $pidG
        Assert-Case -Name 'case-g' -Condition (
            $g.ExitCode -eq 4 -and $g.Output -match '\-Force' -and
            $null -ne $afterG -and $afterG.CreationDate -eq $infoG.CreationDate -and
            (Get-ListenerPid -TargetPort $portG) -eq $pidG
        ) -Detail ("exit=" + $g.ExitCode + " pid=" + $pidG + " alive=" + ($null -ne $afterG) + " out=" + ($g.Output -replace '\s+', ' '))
    }

    Write-Output 'RUN case-g2'
    # (g2) B1: real non-interactive caller (stdin closed), WITHOUT -NonInteractive
    #      and without -Force -> exit 4, message with -Force, instance untouched.
    $portG2 = New-TestPort
    $bgG2 = Start-LauncherBackground -TargetPort $portG2 -Extra @('-NoBrowser')
    $upG2 = Wait-ForPort -TargetPort $portG2 -Seconds 45
    $pidG2 = Get-ListenerPid -TargetPort $portG2
    if (-not $upG2) {
        Assert-Case -Name 'case-g2' -Condition $false -Detail ('Instanz nicht bereit; log=' + (Read-LogText $bgG2.StdOut) + (Read-LogText $bgG2.StdErr))
    } else {
        $infoG2 = Get-ProcessInfo -TargetPid $pidG2
        $g2 = Invoke-LauncherClosedStdin -TargetPort $portG2 -Extra @('-Restart')
        $afterG2 = Get-ProcessInfo -TargetPid $pidG2
        Assert-Case -Name 'case-g2' -Condition (
            $g2.ExitCode -eq 4 -and $g2.Output -match 'keine interaktive Konsole' -and
            $g2.Output -match '\-Force' -and
            $null -ne $afterG2 -and $afterG2.CreationDate -eq $infoG2.CreationDate -and
            (Get-ListenerPid -TargetPort $portG2) -eq $pidG2
        ) -Detail ("exit=" + $g2.ExitCode + " pid=" + $pidG2 + " alive=" + ($null -ne $afterG2) + " out=" + ($g2.Output -replace '\s+', ' '))
    }

    Release-TestPort -TargetPort $portG
    Release-TestPort -TargetPort $portG2

    Write-Output 'RUN case-i'
    # (i) B2: q2f listeners without --port or with a wrong --port are not our
    #     instance: -Status exit 3, -Restart -Force exit 2, process stays alive.
    $portI = New-TestPort
    $stubNoPort = Start-StubInstance -TargetPort $portI
    $beforeI = Get-ProcessInfo -TargetPid $stubNoPort.ListenerPid
    $statusI = Invoke-Launcher -TargetPort $portI -Extra @('-Status')
    $restartI = Invoke-Launcher -TargetPort $portI -Extra @('-Restart', '-Force', '-NoBrowser') -TimeoutSeconds 40
    $afterI = Get-ProcessInfo -TargetPid $stubNoPort.ListenerPid
    $ownersI = @(Get-ListenerOwners -TargetPort $portI)

    $portI2 = New-TestPort
    $stubWrongPort = Start-StubInstance -TargetPort $portI2 -Extra @('--port', "$portI")
    $beforeI2 = Get-ProcessInfo -TargetPid $stubWrongPort.ListenerPid
    $statusI2 = Invoke-Launcher -TargetPort $portI2 -Extra @('-Status')
    $restartI2 = Invoke-Launcher -TargetPort $portI2 -Extra @('-Restart', '-Force', '-NoBrowser') -TimeoutSeconds 40
    $afterI2 = Get-ProcessInfo -TargetPid $stubWrongPort.ListenerPid

    Assert-Case -Name 'case-i' -Condition (
        $statusI.ExitCode -eq 3 -and $statusI.Output -match 'ohne --port' -and
        $restartI.ExitCode -eq 2 -and $restartI.Output -match 'ohne --port' -and
        $null -ne $afterI -and $afterI.CreationDate -eq $beforeI.CreationDate -and
        $ownersI.Count -eq 1 -and $ownersI[0] -eq $stubNoPort.ListenerPid -and
        $statusI2.ExitCode -eq 3 -and $statusI2.Output -match 'abweichendem --port' -and
        $restartI2.ExitCode -eq 2 -and $restartI2.Output -match 'anderen Port' -and
        $null -ne $afterI2 -and $afterI2.CreationDate -eq $beforeI2.CreationDate -and
        (Get-ListenerPid -TargetPort $portI2) -eq $stubWrongPort.ListenerPid
    ) -Detail ("noPort: status=" + $statusI.ExitCode + " restart=" + $restartI.ExitCode + " pidBefore=" + $stubNoPort.ListenerPid + " pidAfter=" + ($ownersI -join ',') + " | wrongPort: status=" + $statusI2.ExitCode + " restart=" + $restartI2.ExitCode + " pidBefore=" + $stubWrongPort.ListenerPid + " pidAfter=" + (Get-ListenerPid -TargetPort $portI2) + " | out=" + (($statusI.Output + $restartI.Output) -replace '\s+', ' '))

    Release-TestPort -TargetPort $portI
    Release-TestPort -TargetPort $portI2

    Write-Output 'RUN case-j'
    # (j) P3: child binds the port and then exits 3 -> launcher exit 6, message names 3
    $portJ = New-TestPort
    $crashLauncher = Join-Path (Join-Path $script:FixtureRoot 'crashwork') 'Start-SciencePDF.ps1'
    $previousCrashPort = $env:PDF_CRASH_PORT
    $env:PDF_CRASH_PORT = "$portJ"
    try {
        $j = Invoke-Launcher -ScriptPath $crashLauncher -TargetPort $portJ -Extra @('-NoBrowser') -TimeoutSeconds 90
    } finally {
        $env:PDF_CRASH_PORT = $previousCrashPort
    }
    Assert-Case -Name 'case-j' -Condition (
        $j.ExitCode -eq 6 -and $j.Output -match 'Exit-Code 3' -and
        (Test-PortFree -TargetPort $portJ)
    ) -Detail ("exit=" + $j.ExitCode + " out=" + ($j.Output -replace '\s+', ' '))

    Write-Output 'RUN case-k'
    # (k) P4: relative -LogPath traversal resolves against PSScriptRoot and is rejected
    $portK = New-TestPort
    $tagK = [guid]::NewGuid().ToString('N')
    $relTarget = '..\..\..\..\h32d-outside-' + $tagK + '.log'
    $outsidePath = [IO.Path]::GetFullPath((Join-Path $script:FixtureRoot $relTarget))
    $k = Invoke-Launcher -TargetPort $portK -Extra @('-NoBrowser', '-LogPath', $relTarget) -TimeoutSeconds 60
    $outsideExists = Test-Path -LiteralPath $outsidePath
    if ($outsideExists) { Remove-Item -LiteralPath $outsidePath -Force -ErrorAction SilentlyContinue }
    Assert-Case -Name 'case-k' -Condition (
        $k.ExitCode -eq 1 -and $k.Output -match 'LogPath muss im Projektordner' -and
        -not $outsideExists -and (Test-PortFree -TargetPort $portK)
    ) -Detail ("exit=" + $k.ExitCode + " outside=" + $outsidePath + " exists=" + $outsideExists + " out=" + ($k.Output -replace '\s+', ' '))

    Write-Output 'RUN case-h'
    # (h) start failure (module missing) with -LogPath -> exit 6, child exit code and log tail visible
    $portH = New-TestPort
    $brokenRoot = Join-Path $script:FixtureRoot 'broken'
    New-Item -ItemType Directory -Path (Join-Path $brokenRoot 'sciencepdf\pipeline\v4') -Force | Out-Null
    Set-Content -LiteralPath (Join-Path $brokenRoot 'sciencepdf\__init__.py') -Value '' -Encoding Ascii
    Set-Content -LiteralPath (Join-Path $brokenRoot 'sciencepdf\pipeline\__init__.py') -Value '' -Encoding Ascii
    Set-Content -LiteralPath (Join-Path $brokenRoot 'sciencepdf\pipeline\v4\__init__.py') -Value '' -Encoding Ascii
    Copy-Item -LiteralPath $LauncherSource -Destination (Join-Path $brokenRoot 'Start-SciencePDF.ps1') -Force
    $brokenLog = Join-Path $script:FixtureRoot 'case-h.log'
    $h = Invoke-Launcher -ScriptPath (Join-Path $brokenRoot 'Start-SciencePDF.ps1') -TargetPort $portH `
        -Extra @('-NoBrowser', '-LogPath', $brokenLog) -TimeoutSeconds 60
    $leftoverH = @(Get-CimInstance Win32_Process -Filter "Name='python.exe'" -ErrorAction SilentlyContinue |
        Where-Object { $_.CommandLine -match ('sciencepdf\.pipeline\.v4\.q2f.*--port ' + $portH + '(\s|$)') })
    Assert-Case -Name 'case-h' -Condition (
        $h.ExitCode -eq 6 -and $h.Output -match 'Start fehlgeschlagen' -and
        $h.Output -match 'Kindprozess-Exitcode:\s*1' -and $h.Output -match 'No module named' -and
        (Test-PortFree -TargetPort $portH) -and $leftoverH.Count -eq 0
    ) -Detail ("exit=" + $h.ExitCode + " leftovers=" + $leftoverH.Count + " out=" + ($h.Output -replace '\s+', ' '))
}
catch {
    Write-Output ("FAIL setup :: " + $_.Exception.Message)
    $script:Failures++
}
finally {
    # Stop only verified fixture instances and processes this script created itself.
    # Foreign test listeners first, so the per-port wait below cannot block on them.
    foreach ($foreignPid in $script:ForeignPids) {
        $info = Get-ProcessInfo -TargetPid $foreignPid
        if ($info -and $info.CommandLine -match 'http\.server') {
            Stop-Process -Id $foreignPid -Force -ErrorAction SilentlyContinue
        }
    }
    foreach ($stubPid in $script:StubPids) {
        $info = Get-ProcessInfo -TargetPid $stubPid
        if ($info -and $info.CommandLine -match 'sciencepdf\.pipeline\.v4\.q2f') {
            Stop-Process -Id $stubPid -Force -ErrorAction SilentlyContinue
        }
    }
    foreach ($port in $script:UsedPorts) {
        foreach ($owner in @(Get-ListenerOwners -TargetPort $port)) {
            if (Test-FixtureInstance -TargetPid $owner) {
                Stop-Process -Id $owner -Force -ErrorAction SilentlyContinue
            }
        }
        [void](Wait-ForPortFree -TargetPort $port -Seconds 20)
    }
    foreach ($proc in $script:LauncherProcs) {
        try {
            if (-not $proc.HasExited) {
                [void]$proc.WaitForExit(10000)
                if (-not $proc.HasExited) { Stop-Process -Id $proc.Id -Force -ErrorAction SilentlyContinue }
            }
        } catch { }
    }
    if (-not $KeepFixture) {
        Remove-Item -LiteralPath $script:FixtureRoot -Recurse -Force -ErrorAction SilentlyContinue
    } else {
        Write-Output "Fixture behalten: $script:FixtureRoot"
    }
}

if ($script:Failures -gt 0) {
    Write-Output ("ERGEBNIS: " + $script:Failures + " Testfall/Testfaelle fehlgeschlagen")
    exit 1
}
Write-Output 'ERGEBNIS: alle Testfaelle bestanden'
exit 0
