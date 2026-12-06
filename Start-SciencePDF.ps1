#requires -Version 5.1
<#
Start-SciencePDF.ps1 - startet die lokale SciencePDF-Oberflaeche (sciencepdf.pipeline.v4.q2f).

Sicherheitsregeln:
  * Nur Prozesse, deren Kommandozeile nachweislich `-m sciencepdf.pipeline.v4.q2f` enthaelt
    und deren Image python/py ist, gelten als eigene SciencePDF-Instanz.
  * Fremde Listener werden nie beendet - auch nicht mit -Restart oder -Force.
  * Vor Stop-Process wird die Identitaet erneut geprueft (PID, Startzeit,
    Kommandozeile) - Schutz gegen PID-Reuse.
  * Port 18768 ist der normale Nutzerport; das Skript beendet dort nur eine
    verifizierte eigene Instanz und nur mit -Restart -Force.

Exitcodes:
  0 = ok / eigene Instanz laeuft
  1 = Konfigurations- oder Aufruffehler (z.B. Deployment-Lock, ungueltiger -LogPath)
  2 = Port durch Fremdprozess belegt oder Prozess nicht verifizierbar (nichts beendet)
  3 = -Status: keine eigene SciencePDF-Instanz auf dem Port
  4 = -Restart ohne -Force im nicht-interaktiven Modus (nichts beendet)
  5 = Prozess beendet, Port wurde nicht frei (Timeout)
  6 = Start fehlgeschlagen: Kindprozess sofort beendet, Port nicht bereit oder
      Kindprozess mit Fehlercode beendet. Der Kind-Exitcode steht nur in der
      Meldung/Logzeile, nie im Exitcode des Skripts (Tabelle bleibt stabil).
#>
[CmdletBinding()]
param(
    [ValidateRange(1, 65535)][int]$Port = 18768,
    [switch]$NoBrowser,
    [string]$EditorWorkspace,
    [switch]$Status,
    [switch]$Restart,
    [switch]$Force,
    [switch]$NonInteractive,
    [ValidateRange(1, 600)][int]$WaitSeconds = 20,
    [string]$LogPath
)

$ErrorActionPreference = 'Stop'

$script:ExitOk = 0
$script:ExitUsage = 1
$script:ExitForeign = 2
$script:ExitNotRunning = 3
$script:ExitNeedsForce = 4
$script:ExitStopTimeout = 5
$script:ExitStartFailed = 6

$script:PythonImagePattern = '^(python[0-9]*|py)(w)?\.exe$'
$script:ModulePattern = '(^|\s)-m\s+sciencepdf\.pipeline\.v4\.q2f(\s|$)'
$script:RestartJustHappened = $false

function Write-Info {
    param([string]$Text)
    # Direct console write: Write-Output would pollute the function return values
    # (exit code / stop result) when callers capture them.
    [Console]::Out.WriteLine($Text)
}

function Get-ListenerOwners {
    param([int]$TargetPort)
    $connections = @(Get-NetTCPConnection -LocalPort $TargetPort -State Listen -ErrorAction SilentlyContinue)
    if ($connections.Count -eq 0) { return @() }
    # IPv4/IPv6 rows of one socket share the same OwningProcess.
    return @($connections | Select-Object -ExpandProperty OwningProcess | Sort-Object -Unique)
}

function Get-ProcessSnapshot {
    param([int]$TargetPid, [int]$Attempts = 4)
    if ($TargetPid -le 0) { return $null }
    $process = $null
    for ($attempt = 0; $attempt -lt $Attempts; $attempt++) {
        $process = Get-CimInstance Win32_Process -Filter "ProcessId=$TargetPid" -ErrorAction SilentlyContinue
        # A missing process ends the loop; an empty command line is retried, because
        # CIM/WMI can answer incompletely right after process creation or under load.
        if (-not $process) { return $null }
        if (-not [string]::IsNullOrWhiteSpace([string]$process.CommandLine)) { break }
        Start-Sleep -Milliseconds 150
    }
    if (-not $process) { return $null }
    return [pscustomobject]@{
        Pid         = [int]$process.ProcessId
        ParentPid   = [int]$process.ParentProcessId
        Name        = [string]$process.Name
        CommandLine = [string]$process.CommandLine
        StartTime   = $process.CreationDate
    }
}

# Classifies a listener: 'eigene' requires the q2f module AND the matching --port
# value. A q2f process without --port (or with a different port) is NOT verifiable
# as our instance - it must never be stopped.
function Get-SciencePdfIdentity {
    param($Snapshot, [int]$ExpectedPort)
    if (-not $Snapshot) { return 'unlesbar' }
    if ($Snapshot.Name -notmatch $script:PythonImagePattern) { return 'fremd' }
    if ([string]::IsNullOrWhiteSpace($Snapshot.CommandLine)) { return 'unlesbar' }
    if ($Snapshot.CommandLine -notmatch $script:ModulePattern) { return 'fremd' }
    $match = [regex]::Match($Snapshot.CommandLine, '--port(?:=|\s+)(\d+)')
    if (-not $match.Success) { return 'ohneport' }
    if ([int]$match.Groups[1].Value -ne $ExpectedPort) { return 'falschport' }
    return 'eigene'
}

function Test-SciencePdfProcess {
    param($Snapshot, [int]$ExpectedPort)
    return ((Get-SciencePdfIdentity -Snapshot $Snapshot -ExpectedPort $ExpectedPort) -eq 'eigene')
}

function Get-PortState {
    param([int]$TargetPort)
    $owners = @(Get-ListenerOwners -TargetPort $TargetPort)
    if ($owners.Count -eq 0) {
        return [pscustomobject]@{ State = 'frei'; Owners = @(); Snapshot = $null }
    }
    if ($owners.Count -gt 1) {
        $snapshots = @($owners | ForEach-Object { Get-ProcessSnapshot -TargetPid $_ })
        return [pscustomobject]@{ State = 'mehrdeutig'; Owners = $owners; Snapshot = $snapshots[0] }
    }
    $snapshot = Get-ProcessSnapshot -TargetPid ([int]$owners[0])
    if (-not $snapshot) {
        return [pscustomobject]@{ State = 'unlesbar'; Owners = $owners; Snapshot = $null }
    }
    $state = Get-SciencePdfIdentity -Snapshot $snapshot -ExpectedPort $TargetPort
    return [pscustomobject]@{ State = $state; Owners = $owners; Snapshot = $snapshot }
}

# Interactive only with a real console: -NonInteractive, a non-interactive session
# or redirected/closed stdin all mean "no prompt allowed".
function Test-InteractiveConsole {
    if ($NonInteractive) { return $false }
    if (-not [Environment]::UserInteractive) { return $false }
    try {
        if ([Console]::IsInputRedirected) { return $false }
    } catch {
        return $false
    }
    return $true
}

function Format-Timestamp {
    param($Value)
    if ($Value -is [datetime]) { return $Value.ToString('yyyy-MM-dd HH:mm:ss') }
    return [string]$Value
}

function Write-PortDetails {
    param($State, [int]$TargetPort)
    Write-Info ("  Port          : " + $TargetPort)
    if ($State.Snapshot) {
        Write-Info ("  PID           : " + $State.Snapshot.Pid)
        Write-Info ("  Image         : " + $State.Snapshot.Name)
        Write-Info ("  Startzeit     : " + (Format-Timestamp $State.Snapshot.StartTime))
        Write-Info ("  Kommandozeile : " + $State.Snapshot.CommandLine)
    } else {
        $pidText = if ($State.Owners.Count -gt 0) { ($State.Owners -join ', ') } else { '-' }
        $cmdText = if ($State.Owners.Count -gt 0) { 'nicht lesbar' } else { '-' }
        Write-Info ("  PID           : " + $pidText)
        Write-Info ("  Kommandozeile : " + $cmdText)
    }
}

function Resolve-LogTarget {
    param([string]$Path)
    if ([string]::IsNullOrWhiteSpace($Path)) { return $null }
    try {
        # Relative paths are relative to the script location, never to the
        # caller's working directory (otherwise traversal escapes are resolved
        # against an unpredictable base).
        if (-not [IO.Path]::IsPathRooted($Path)) {
            $Path = Join-Path $PSScriptRoot $Path
        }
        $full = [IO.Path]::GetFullPath($Path)
    } catch {
        throw "Ungueltiger -LogPath: $Path"
    }
    $parent = [IO.Path]::GetDirectoryName($full)
    # Only project folder or temp directory: no writes anywhere else, and the
    # containment check runs before any filesystem probing of foreign paths.
    $rootFull = [IO.Path]::GetFullPath($PSScriptRoot).TrimEnd('\') + '\'
    $tempFull = [IO.Path]::GetFullPath([IO.Path]::GetTempPath()).TrimEnd('\') + '\'
    $insideRoot = $full.StartsWith($rootFull, [StringComparison]::OrdinalIgnoreCase)
    $insideTemp = $full.StartsWith($tempFull, [StringComparison]::OrdinalIgnoreCase)
    if (-not ($insideRoot -or $insideTemp)) {
        throw "-LogPath muss im Projektordner oder im Temp-Verzeichnis liegen: $full"
    }
    if (-not (Test-Path -LiteralPath $parent -PathType Container)) {
        throw "Verzeichnis fuer -LogPath existiert nicht: $parent"
    }
    if (Test-Path -LiteralPath $full -PathType Container) {
        throw "-LogPath zeigt auf ein Verzeichnis: $full"
    }
    return $full
}

function ConvertTo-ArgToken {
    param([string]$Value)
    if ($Value -notmatch '[\s"]') { return $Value }
    $escaped = $Value -replace '(\\*)"', '$1$1\"'
    $escaped = $escaped -replace '(\\+)$', '$1$1'
    return '"' + $escaped + '"'
}

function Read-LogTail {
    param([string]$Path, [int]$Lines = 20)
    if ([string]::IsNullOrWhiteSpace($Path)) { return @() }
    if (-not (Test-Path -LiteralPath $Path)) { return @() }
    try {
        return @(Get-Content -LiteralPath $Path -Tail $Lines -ErrorAction Stop)
    } catch {
        return @("[Logdatei nicht lesbar: " + $_.Exception.Message + "]")
    }
}

function Write-StartFailure {
    param([int]$TargetPort, $ChildProcess, [string]$StdOutPath, [string]$StdErrPath, [string]$Reason)
    $childCode = 'unbekannt'
    if ($ChildProcess) {
        try {
            if ($ChildProcess.HasExited) { $childCode = [string]$ChildProcess.ExitCode }
        } catch { }
    }
    Write-Info 'SciencePDF-Start fehlgeschlagen.'
    Write-Info ("  Port                : " + $TargetPort)
    Write-Info ("  Grund               : " + $Reason)
    Write-Info ("  Kindprozess-Exitcode: " + $childCode)
    if ($StdOutPath) {
        Write-Info ("  Logdatei            : " + $StdOutPath)
        if ($StdErrPath) { Write-Info ("  Fehler-Logdatei     : " + $StdErrPath) }
        $tail = @()
        $tail += Read-LogTail -Path $StdOutPath -Lines 20
        $tail += Read-LogTail -Path $StdErrPath -Lines 20
        $tail = @($tail | Where-Object { $_ -ne $null -and $_ -ne '' })
        if ($tail.Count -gt 0) {
            Write-Info '  Letzte Logzeilen:'
            foreach ($line in ($tail | Select-Object -Last 20)) { Write-Info ("    " + $line) }
        } else {
            Write-Info '  (Logdatei ist leer)'
        }
    } else {
        Write-Info '  Hinweis             : mit -LogPath <datei> werden stdout/stderr des Kindprozesses gespeichert.'
    }
    Write-Info '  Ursachen pruefen    : Port belegt? Modul sciencepdf.pipeline.v4.q2f vorhanden? Deployment-Lock?'
}

function Stop-VerifiedInstance {
    param($Snapshot, [int]$TargetPort)
    # Re-check identity right before stopping (PID reuse protection).
    $fresh = Get-ProcessSnapshot -TargetPid $Snapshot.Pid
    if (-not $fresh) {
        Write-Info ("Prozess " + $Snapshot.Pid + " ist bereits beendet; Port " + $TargetPort + " wird geprueft.")
        return $script:ExitOk
    }
    if ($fresh.StartTime -ne $Snapshot.StartTime) {
        Write-Info ("Abbruch: Startzeit von PID " + $Snapshot.Pid + " hat sich geaendert (PID-Reuse?). Nichts beendet.")
        return $script:ExitForeign
    }
    if (-not (Test-SciencePdfProcess -Snapshot $fresh -ExpectedPort $TargetPort)) {
        Write-Info ("Abbruch: PID " + $Snapshot.Pid + " ist keine verifizierte SciencePDF-Instanz mehr. Nichts beendet.")
        return $script:ExitForeign
    }

    Write-Info ("Beende SciencePDF (PID " + $Snapshot.Pid + ", Port " + $TargetPort + ") ...")
    Stop-Process -Id $Snapshot.Pid -Force -ErrorAction Stop

    $deadline = (Get-Date).AddSeconds($WaitSeconds)
    while ((Get-Date) -lt $deadline) {
        $remainingOwner = $false
        foreach ($owner in @(Get-ListenerOwners -TargetPort $TargetPort)) {
            if ($owner -eq $Snapshot.Pid) { $remainingOwner = $true }
        }
        $stillThere = $null -ne (Get-ProcessSnapshot -TargetPid $Snapshot.Pid)
        if (-not $remainingOwner -and -not $stillThere) { return $script:ExitOk }
        Start-Sleep -Milliseconds 200
    }
    Write-Info ("Port " + $TargetPort + " wurde nach dem Beenden von PID " + $Snapshot.Pid + " nicht frei (Timeout " + $WaitSeconds + " s).")
    return $script:ExitStopTimeout
}

function Start-SciencePdfProcess {
    param([int]$TargetPort)

    $pyCommand = Get-Command 'py.exe' -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
    if (-not $pyCommand) {
        $pyCommand = Get-Command 'py' -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
    }
    if (-not $pyCommand) {
        Write-Info 'SciencePDF-Start fehlgeschlagen: py.exe (Python-Launcher) wurde nicht gefunden.'
        return $script:ExitStartFailed
    }

    $argumentTokens = @('-3.13', '-X', 'utf8', '-B', '-m', 'sciencepdf.pipeline.v4.q2f', '--port', "$TargetPort")
    $env:PYTHONPATH = if ($env:PYTHONPATH) { (Join-Path $PSScriptRoot 'src') + ';' + $env:PYTHONPATH } else { Join-Path $PSScriptRoot 'src' }
    if ($EditorWorkspace) { $argumentTokens += @('--editor-workspace', $EditorWorkspace) }
    if (-not $NoBrowser) { $argumentTokens += '--open' }
    $argumentLine = (($argumentTokens | ForEach-Object { ConvertTo-ArgToken ([string]$_) }) -join ' ')

    $stdoutPath = $null
    $stderrPath = $null
    if ($LogPath) {
        $stdoutPath = Resolve-LogTarget -Path $LogPath
        $stderrPath = $stdoutPath + '.err'
    }

    $startParams = @{
        FilePath     = $pyCommand.Source
        ArgumentList = $argumentLine
        PassThru     = $true
        NoNewWindow  = $true
    }
    if ($stdoutPath) {
        $startParams['RedirectStandardOutput'] = $stdoutPath
        $startParams['RedirectStandardError'] = $stderrPath
    }

    try {
        $child = Start-Process @startParams
        # Cache the process handle: without it Windows PowerShell drops the handle and
        # ExitCode stays empty after the child exits.
        $null = $child.Handle
    } catch {
        Write-Info ("SciencePDF-Start fehlgeschlagen: " + $_.Exception.Message)
        return $script:ExitStartFailed
    } finally {
        $env:PYTHONPATH = $prevPyPath
    }

    # Wait until the port is served by a verified instance (or the launcher died).
    $deadline = (Get-Date).AddSeconds($WaitSeconds)
    $state = $null
    $childExited = $false
    $graceDeadline = $null
    while ((Get-Date) -lt $deadline) {
        try { $childExited = $child.HasExited } catch { $childExited = $false }
        $current = Get-PortState -TargetPort $TargetPort
        if ($current.State -eq 'eigene') { $state = $current; break }
        if ($current.State -ne 'frei') {
            # Listener present but not verified yet: short grace period, because a
            # just-created process can briefly look unreadable via CIM.
            if (-not $graceDeadline) { $graceDeadline = (Get-Date).AddSeconds(5) }
            if ((Get-Date) -ge $graceDeadline) { $state = $current; break }
        } else {
            $graceDeadline = $null
        }
        if ($childExited) { break }
        Start-Sleep -Milliseconds 200
    }
    if (-not $state -or $state.State -eq 'frei') {
        $reason = if ($childExited) { 'Kindprozess hat sich sofort beendet, Port blieb frei.' } else { 'Port wurde nicht bereit (Timeout).' }
        Write-StartFailure -TargetPort $TargetPort -ChildProcess $child -StdOutPath $stdoutPath -StdErrPath $stderrPath -Reason $reason
        # Cleanup is limited to our own launcher child and its verified python
        # successor (same parent PID, q2f module, matching port). Identity is
        # re-checked immediately before every Stop-Process (PID reuse protection).
        $childId = $child.Id
        foreach ($owner in @(Get-ListenerOwners -TargetPort $TargetPort)) {
            $snapshot = Get-ProcessSnapshot -TargetPid $owner
            if (-not $snapshot) { continue }
            if ($snapshot.ParentPid -ne $childId) { continue }
            if (-not (Test-SciencePdfProcess -Snapshot $snapshot -ExpectedPort $TargetPort)) { continue }
            $fresh = Get-ProcessSnapshot -TargetPid $owner
            if (-not $fresh) { continue }
            if ($fresh.StartTime -ne $snapshot.StartTime) { continue }
            if ($fresh.CommandLine -ne $snapshot.CommandLine) { continue }
            Stop-Process -Id $owner -Force -ErrorAction SilentlyContinue
        }
        if (-not $childExited) { Stop-Process -Id $childId -Force -ErrorAction SilentlyContinue }
        # Give the socket a moment; the start failure must not leave the port busy.
        $cleanupDeadline = (Get-Date).AddSeconds(5)
        while ((Get-Date) -lt $cleanupDeadline) {
            if (@(Get-ListenerOwners -TargetPort $TargetPort).Count -eq 0) { break }
            Start-Sleep -Milliseconds 200
        }
        return $script:ExitStartFailed
    }

    if ($state.State -ne 'eigene') {
        Write-Info ("Port " + $TargetPort + " wurde nach dem Start von einem nicht verifizierbaren Prozess belegt (PID " + ($state.Owners -join ', ') + ").")
        Write-Info 'Es wird nichts beendet. Bitte Port pruefen.'
        return $script:ExitForeign
    }

    $instancePid = $state.Snapshot.Pid
    $verb = if ($script:RestartJustHappened) { 'neu gestartet' } else { 'gestartet' }
    Write-Info ("SciencePDF " + $verb + ": http://127.0.0.1:" + $TargetPort + "/  (PID " + $instancePid + ", Port " + $TargetPort + ")")
    if (-not $NoBrowser) { Write-Info 'Der Browser wird von SciencePDF geoeffnet.' }
    Write-Info 'Beenden mit Ctrl+C.'

    $childCode = 0
    try {
        $child.WaitForExit()
        $childCode = $child.ExitCode
        if ($null -eq $childCode) { $childCode = 0 }
    } catch {
        $childCode = 0
    }
    if ($childCode -ne 0) {
        Write-Info ("SciencePDF wurde mit Exit-Code " + $childCode + " beendet.")
        if ($stdoutPath) {
            foreach ($line in (Read-LogTail -Path $stdoutPath -Lines 10)) { Write-Info ("    " + $line) }
            foreach ($line in (Read-LogTail -Path $stderrPath -Lines 10)) { Write-Info ("    " + $line) }
        }
        # Exit code table: a failed start is always 6; the child's own code is
        # reported in the message/log only, never as the launcher's exit code.
        return $script:ExitStartFailed
    }
    return $script:ExitOk
}

function Invoke-Main {
    $startOrRestart = -not $Status
    if ($startOrRestart -and (Test-Path -LiteralPath (Join-Path $PSScriptRoot '.sciencepdf-deploy.lock'))) {
        Write-Info 'SciencePDF deployment in progress (.sciencepdf-deploy.lock). Start abgebrochen.'
        return $script:ExitUsage
    }

    $state = Get-PortState -TargetPort $Port

    if ($Status) {
        Write-Info 'SciencePDF-Status'
        switch ($state.State) {
            'eigene' {
                Write-Info '  Instanz       : eigene SciencePDF-Instanz'
                Write-PortDetails -State $state -TargetPort $Port
                return $script:ExitOk
            }
            'frei' {
                Write-Info ("Keine SciencePDF-Instanz auf Port " + $Port + ".")
                Write-PortDetails -State $state -TargetPort $Port
                return $script:ExitNotRunning
            }
            'ohneport' {
                Write-Info ("Keine eigene SciencePDF-Instanz auf Port " + $Port + ".")
                Write-Info '  Instanz       : Instanz ohne --port, nicht als eigene verifizierbar - wird nicht beendet.'
                Write-PortDetails -State $state -TargetPort $Port
                return $script:ExitNotRunning
            }
            'falschport' {
                Write-Info ("Keine eigene SciencePDF-Instanz auf Port " + $Port + ".")
                Write-Info '  Instanz       : q2f mit abweichendem --port, nicht als eigene verifizierbar - wird nicht beendet.'
                Write-PortDetails -State $state -TargetPort $Port
                return $script:ExitNotRunning
            }
            default {
                Write-Info ("Keine eigene SciencePDF-Instanz auf Port " + $Port + ".")
                Write-Info '  Instanz       : FREMD bzw. nicht verifizierbar - wird nicht beendet.'
                Write-PortDetails -State $state -TargetPort $Port
                return $script:ExitNotRunning
            }
        }
    }

    if ($state.State -ne 'frei' -and $state.State -ne 'eigene') {
        switch ($state.State) {
            'ohneport' {
                Write-Info ("Port " + $Port + " ist belegt: Instanz ohne --port, nicht als eigene verifizierbar.")
            }
            'falschport' {
                Write-Info ("Port " + $Port + " ist belegt: Kommandozeile nennt einen anderen Port, nicht als eigene verifizierbar.")
            }
            default {
                Write-Info ("Port " + $Port + " ist durch einen Fremdprozess belegt.")
            }
        }
        Write-PortDetails -State $state -TargetPort $Port
        Write-Info 'SciencePDF wird nicht gestartet. Der Prozess wird nicht beendet.'
        Write-Info 'Bitte anderen Port waehlen (-Port <n>) oder den Prozess selbst pruefen.'
        return $script:ExitForeign
    }

    if (-not $Restart) {
        if ($state.State -eq 'eigene') {
            Write-Info ("SciencePDF laeuft bereits (PID " + $state.Snapshot.Pid + ") auf Port " + $Port + ".")
            Write-Info 'Neustart mit: Start-SciencePDF.ps1 -Restart -Force'
            return $script:ExitOk
        }
        return (Start-SciencePdfProcess -TargetPort $Port)
    }

    # -Restart
    if ($state.State -eq 'eigene') {
        if (-not $Force) {
            if (-not (Test-InteractiveConsole)) {
                Write-Info ("Neustart von PID " + $state.Snapshot.Pid + " auf Port " + $Port + " nicht erlaubt: keine interaktive Konsole (stdin umgeleitet/geschlossen oder -NonInteractive).")
                Write-Info 'Es wurde nichts beendet. Neustart mit -Force erzwingen.'
                return $script:ExitNeedsForce
            }
            $answer = Read-Host ("SciencePDF (PID " + $state.Snapshot.Pid + ", Port " + $Port + ") beenden und neu starten? [j/N]")
            # Null-safe: with closed stdin Read-Host yields AutomationNull. In
            # PowerShell 5.1 that is an empty pipeline for -notmatch, so the
            # comparison produces no output and the branch would be skipped -
            # the kill would run. Normalise to '' first (a literal $null would
            # match-replace to '' and evaluate True, but AutomationNull does not).
            $answerText = if ($null -eq $answer) { '' } else { ([string]$answer).Trim() }
            if ($answerText -notmatch '^(j|ja|y|yes)$') {
                Write-Info 'Abgebrochen; die laufende Instanz bleibt aktiv. Neustart nur mit -Force.'
                return $script:ExitNeedsForce
            }
        }
        $stopResult = Stop-VerifiedInstance -Snapshot $state.Snapshot -TargetPort $Port
        if ($stopResult -ne $script:ExitOk) { return $stopResult }
    } else {
        Write-Info ("Keine laufende SciencePDF-Instanz auf Port " + $Port + "; starte neu.")
    }

    $script:RestartJustHappened = $true
    return (Start-SciencePdfProcess -TargetPort $Port)
}

$exitCode = $script:ExitUsage
Push-Location -LiteralPath $PSScriptRoot
try {
    $exitCode = Invoke-Main
} catch {
    Write-Info ("SciencePDF-Startfehler: " + $_.Exception.Message)
    $exitCode = $script:ExitUsage
} finally {
    Pop-Location
}
exit $exitCode
