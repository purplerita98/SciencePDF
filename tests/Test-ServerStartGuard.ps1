# Run with Windows PowerShell 5.1; no llama-server binary is executed.
param([string]$WorkerRoot, [string]$WorkerId)
$ErrorActionPreference = 'Stop'
$guard = Join-Path $PSScriptRoot '../knowledge-work/v52/ServerStartGuard.ps1'
if (!(Test-Path -LiteralPath $guard)) { throw 'RED: project startup guard is not implemented' }
. $guard

function Assert-Equal($Actual, $Expected, $Name) {
    if ($Actual -cne $Expected) { throw "$Name : expected [$Expected], got [$Actual]" }
}
function New-FixtureSpec([int]$Port = 18085) {
    @{ Port = $Port; ModelId = 'fixture'; Exe = 'C:\fixture\llama-server.exe'; Arguments = @('--port', "$Port", '--alias', 'fixture') }
}
if ($WorkerRoot) {
    function Get-GuardSnapshot {
        $processes = @(if (Test-Path (Join-Path $WorkerRoot pending)) { @{ Pid = 41; Port = 18085 } })
        @{ Processes = $processes; Listeners = @() }
    }
    function Start-GuardProcess($Spec, $Prepared) {
        Start-Sleep -Milliseconds 900
        Add-Content (Join-Path $WorkerRoot pending) $PID
        [pscustomobject]@{ Id = 41 }
    }
    Set-Content (Join-Path $WorkerRoot "worker-$WorkerId") $PID
    $clock = [Diagnostics.Stopwatch]::StartNew()
    while (!(Test-Path (Join-Path $WorkerRoot go))) {
        if ($clock.ElapsedMilliseconds -gt 20000) { throw 'Test start barrier timed out' }
        Start-Sleep -Milliseconds 25
    }
    try { (Invoke-ServerStartGuard -Spec (New-FixtureSpec) -LogDirectory $WorkerRoot -LockName (Get-Content (Join-Path $WorkerRoot lock))).Action }
    catch { if ($_.Exception.Message -notlike '*pending*') { throw }; 'reject-pending' }
    exit 0
}

$roundTrip = @('a b','a"b','C:\a b\','','--port=18085')
$line = ConvertTo-GuardArgumentLine $roundTrip
$parsed = @(ConvertFrom-GuardCommandLine "fixture.exe $line" | Select-Object -Skip 1)
Assert-Equal ($parsed | ConvertTo-Json -Compress) ($roundTrip | ConvertTo-Json -Compress) 'Windows argv round trip'
Assert-Equal (Get-GuardPort @('-p=18085')) 18085 'port equals syntax'
Assert-Equal (Get-GuardPort @('--port','18085','-p','18086')) $null 'ambiguous port fails closed'

function Start-GuardProcess($Spec, $Prepared) {
    $script:started++
    [pscustomobject]@{ Id = 41 }
}
function Get-GuardSnapshot { $script:snapshot }
function Get-GuardApiIdentity([int]$Port) { $script:identity }

$root = Join-Path $env:TMPDIR ('server-guard-' + [guid]::NewGuid())
$null = New-Item -ItemType Directory -Path $root
try {
    $spec = New-FixtureSpec
    $script:started = 0
    $script:snapshot = @{ Processes = @(); Listeners = @() }
    $config = @{ Spec = $spec; LogDirectory = $root; LockName = 'Local\SciencePDF-Guard-Test-' + [guid]::NewGuid() }
    $result = Invoke-ServerStartGuard @config
    Assert-Equal $result.Action 'start' 'empty host starts'
    Assert-Equal $result.Pid 41 'reports spawned PID'
    Assert-Equal $script:started 1 'spawns exactly once'
    $events = @(Get-ChildItem -LiteralPath $root -Filter '*.json' | ForEach-Object { Get-Content $_.FullName -Raw | ConvertFrom-Json })
    Assert-Equal (@($events | Where-Object action -eq 'start').Count) 1 'start logged'
    'PASS empty host starts and logs'
    function New-FixtureProcess([int]$ServerPid, $Port, $Profile = $spec) {
        @{ Pid = $ServerPid; Birth = 'fixture-birth'; Port = $Port; Exe = $Profile.Exe; Arguments = $Profile.Arguments }
    }
    function New-FixtureListener([int]$ServerPid, [int]$Port = 18085) {
        @{ OwningProcess = $ServerPid; LocalPort = $Port; LocalAddress = '127.0.0.1' }
    }
    function Assert-Reject([string]$Reason, [hashtable]$Extra = @{}) {
        $before = $script:started
        $failure = try { $null = Invoke-ServerStartGuard @config @Extra; $null } catch { $_.Exception.Message }
        if (!$failure -or $failure -notlike "*$Reason*") { throw "Expected reject [$Reason], got [$failure]" }
        Assert-Equal $script:started $before 'reject must not spawn'
        "PASS rejected: $Reason"
    }
    $single = New-FixtureProcess 41 $spec.Port
    $script:snapshot.Processes = @($single)
    Assert-Reject 'pending'
    $single.Port = $null
    Assert-Reject 'unknown port'
    $single.Port = $spec.Port
    $script:snapshot.Listeners = @(New-FixtureListener 99)
    Assert-Reject 'port owner'
    $script:snapshot.Listeners = @( (New-FixtureListener 41), (New-FixtureListener 99) )
    Assert-Reject 'multiple listener PIDs'
    $script:snapshot.Listeners = @(New-FixtureListener 41)
    $script:identity = 'wrong-model'
    Assert-Reject 'API identity'
    $script:identity = $spec.ModelId
    $single.Arguments = @('--port', "$($spec.Port)", '--alias', 'different')
    Assert-Reject 'launch profile'
    $single.Arguments = $spec.Arguments
    $result = Invoke-ServerStartGuard @config -Prepare { throw 'reuse must not run prepare' }
    Assert-Equal $result.Action 'reuse' 'verified server reused'
    Assert-Equal $result.Pid 41 'reuse PID'
    Assert-Equal $script:started 1 'reuse must not spawn'
    'PASS verified PID, launch profile and API identity reused'
    $script:snapshot.Processes += New-FixtureProcess 42 18086 (New-FixtureSpec 18086)
    Assert-Reject 'Solo' @{ Solo = $true }
    Assert-Equal (Invoke-ServerStartGuard @config).Action 'reuse' 'reuse at cap'
    $script:snapshot.Listeners = @()
    $single.Port = 18081
    Assert-Reject 'two-server cap'
    $script:snapshot.Processes = @($single)
    Assert-Reject 'designated port' @{ ExclusivePorts = @(18081) }
    Assert-Reject 'required server' @{ RequiredServer = (New-FixtureSpec 18086) }
    Assert-Reject 'ReuseOnly' @{ ReuseOnly = $true; Prepare = { throw 'must not prepare' } }
    $events = @(Get-ChildItem -LiteralPath $root -Filter '*.json' | ForEach-Object { Get-Content $_.FullName -Raw | ConvertFrom-Json })
    Assert-Equal (@($events | Where-Object action -eq 'reuse').Count) 2 'reuse logged'
    Assert-Equal (@($events | Where-Object action -eq 'reject').Count) 11 'rejections logged'

    $race = (New-Item -ItemType Directory -Path (Join-Path $root race)).FullName
    Set-Content (Join-Path $race lock) ('Global\SciencePDF-Guard-Test-' + [guid]::NewGuid())
    $workers = @()
    try {
        foreach ($i in 1,2) {
            $line = ConvertTo-GuardArgumentLine @('-NoProfile','-ExecutionPolicy','Bypass','-File',$PSCommandPath,'-WorkerRoot',$race,'-WorkerId',"$i")
            $worker = Start-Process (Join-Path $PSHOME powershell.exe) -ArgumentList $line -PassThru -NoNewWindow `
                -RedirectStandardOutput (Join-Path $race "$i.out") -RedirectStandardError (Join-Path $race "$i.err")
            $null = $worker.Handle # Keep a native handle so ExitCode survives process exit.
            $workers += $worker
        }
        $clock = [Diagnostics.Stopwatch]::StartNew()
        while (@(Get-ChildItem $race -Filter 'worker-*').Count -lt 2) {
            if ($clock.ElapsedMilliseconds -gt 15000) { throw 'Workers did not reach barrier' }
            Start-Sleep -Milliseconds 25
        }
        Set-Content (Join-Path $race go) 'go'
        foreach ($worker in $workers) {
            if (!$worker.WaitForExit(20000) -or $worker.ExitCode -ne 0) { throw "Worker failed: $(Get-Content (Join-Path $race '*.err') -Raw)" }
        }
        Assert-Equal (@(Get-Content (Join-Path $race pending)).Count) 1 'one spawn across two processes'
        Assert-Equal ((Get-Content (Join-Path $race '*.out') | Sort-Object) -join ',') 'reject-pending,start' 'cross-process decisions'
        $raceEvents = @(Get-ChildItem $race -Filter '*.json' | ForEach-Object { Get-Content $_.FullName -Raw | ConvertFrom-Json })
        Assert-Equal (($raceEvents.action | Sort-Object) -join ',') 'reject,start,start-request' 'cross-process audit'
        Assert-Equal (@($raceEvents.launcher_pid | Sort-Object -Unique).Count) 2 'separate Windows launcher PIDs'
        'PASS concurrent Windows race: one fixture start, one pending reject'
    } finally {
        foreach ($worker in $workers) { if (!$worker.HasExited) { $worker.Kill(); $worker.WaitForExit() }; $worker.Dispose() }
    }
} finally { Remove-Item -LiteralPath $root -Recurse -Force }
