# Windows llama-server startup guard

Portbelegung: verbindlich in [`../MODEL-PORTS.md`](../../MODEL-PORTS.md). Dieses Dokument regelt nur die Startfreigabe für Textports 8081–8084.

Run from the project root with Windows PowerShell 5.1. These commands **cannot start a model**; omit `-ReuseOnly` only when a launch is authorized:

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\tests\Test-ServerStartGuard.ps1
python -B -m unittest discover -s tests -p test_server_launch_routes.py -v
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\knowledge-work\v52\Start-Pepper.ps1 -ReuseOnly
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\knowledge-work\v52\Start-Socratic.ps1 -ReuseOnly
```

Use `knowledge-work/v52/Start-TextPilot.ps1` with the existing `-Port`, `-Context`, `-Layers`, `-Cache`, `-Flash` and `-Solo` options. It also accepts `-ReuseOnly`. Without `-Solo` the exact Pepper profile must be healthy; `-Solo` requires no other llama-server process or designated listener at admission, not exclusive use for the life of the pilot. Only one designated text port (8081–8084) can be occupied or pending when admitting a text pilot. The TextPilot resource checks and fresh-start readiness/inference probe remain in place. Pepper uses the existing 8085 / 16,384-token CMD profile and Socratic the existing 8086 / 8,192-token CMD profile. The latter is not the historical 65,536-token benchmark profile. New Pepper/Socratic starts return a spawn PID, not a ready signal; check again with `-ReuseOnly` before benchmarking.

## Decision rules

- All three entrypoints share a Windows `Global\SciencePDF-Llama-ServerStart-v1` mutex across processes. The guard takes a fresh process/listener census under the lock, holds it through preflight and child creation, and releases it before waiting for model readiness. Lock timeout or failed census rejects the launch.
- It counts all visible `llama-server.exe` processes, not only designated ports or active listeners. A pending process consumes a slot; a pending request for its port is rejected, not retried or duplicated. Missing/ambiguous port information fails closed even if no listener is visible. A third process cannot be admitted; verified reuse is allowed at two. More than two already present is rejected without stopping anything.
- Reuse requires a single process claiming the port, exactly one listener PID for that port, matching executable and ordered Windows arguments, and loopback `/health` plus the exact single ID returned by `/v1/models`. The guard rechecks PID, process creation time and port ownership after probing. Reordered or otherwise unmatched arguments are rejected even if behavior might be equivalent. This verifies identity, not all effective runtime settings or resource headroom. Treat startup guards as distinct from benchmark preflight.
- Audit records are individual JSON files in `knowledge-work/v52/server-start-guard-events/` with UTC timestamp, launcher PID, server PID when known, port, model and reason. `start-request` is written before spawn; `start` records the spawned PID (not readiness), `reuse` records the verified PID, and `reject` records the refusal. A post-spawn audit failure may leave the child running; inspect the PID and logs before retrying.
- This serializes **cooperating launchers**, not direct CMD/EXE invocations, renamed binaries or other tools that ignore the mutex. The original CMDs are unchanged and can still bypass admission. The guard does not stop or replace existing processes. No productive model, context or Hermes configuration was edited.

## Launcher audit

| Entry point | Route |
| --- | --- |
| `Start-TextPilot.ps1` | Calls `Invoke-ServerStartGuard` for text ports 8081–8084. |
| `Start-Pepper.ps1`, `Start-Socratic.ps1` | Use the profiles in `ServerLaunchProfiles.ps1`, which calls the same guard. |
| v5.2 benchmark runbooks | Check the exact live profiles through those PowerShell launchers with `-ReuseOnly`; stop on refusal. Benchmark-specific checks still apply. |
| `Measure-Reasoning.ps1`, `measure_socratic.py` | Spawn Python measurement/agent workers, not a model server. HTTP clients and PID probes are not launchers. |
| Project and `webui/` review CMDs, `webui/Test-WebUI.cmd` | Run the review HTTP server or UI tests, not a model. Leave them outside the model guard. |
| `../models/PepperOCR-VL/Start-PepperOCR.cmd`, `../models/Qwen3-4B-Socratic/Start-Qwen3-4B-Socratic.cmd` | Direct model starts outside the project. These production CMDs and their shortcuts were not changed. |

The guard owns the only direct model spawn found in the project. The route test checks the three benchmark runbooks and scans project shell launchers for recognizable direct binary or legacy CMD references. It is a regression check, not a runtime enforcement mechanism.

## Future CMD migration (not applied)

1. After explicit approval, back up the two production CMDs outside the active shortcut locations. Record the shortcut targets and working directories. Start with copies in a scratch directory, not the production files.
2. Replace each CMD's launch body with **one** delegation to the matching guarded PowerShell script: `Start-PepperOCR.cmd` → `Start-Pepper.ps1`; `Start-Qwen3-4B-Socratic.cmd` → `Start-Socratic.ps1`. Invoke PowerShell by `-File` with a quoted script path resolved relative to the CMD (the deployed `..\..\scientific-pdf-pipeline\knowledge-work\v52\` path from each model directory). Keep executable and ordered model arguments in the PowerShell profiles, not the CMDs; preserve Pepper 16K and Socratic 8K.
3. Keep the call chain one-way: **shortcut → CMD → PowerShell profile → guard → EXE**. Neither PowerShell nor the guard may call a legacy CMD or shortcut. Relay the PowerShell exit code with `exit /b`; if retaining a `pause`, capture the code immediately after PowerShell returns. Never fall back to an EXE, backup CMD, retry loop, or another wrapper on refusal. The CMD returns after guard admission, not when the server exits or is ready.
4. Test the scratch wrappers with stub PowerShell entry points first: correct profile, quoted paths with spaces, exactly one call, and success/failure exit codes relayed unchanged. Run the fake-spawn guard suite; validate live routing only with `-ReuseOnly`. Removing that switch from a deployed wrapper to permit launches requires a separate authorization and verification window. If migration fails, leave launches disabled; restoring the backup also restores the bypass.

## Verification and history

- The suite ran on Windows PowerShell 5.1. Two separate Windows launcher processes raced through the real named mutex using a shared synthetic process census and a fake spawn: one `start`, one `reject` for a pending process. Tests also cover the two-process cap, listener/PID mismatch, API/model mismatch, exact-profile reuse and audit events. No real model start, stop or inference was performed.
- Live `-ReuseOnly` calls verified existing Pepper PID 1736 on 8085 and Socratic PID 7644 on 8086. Read-only `/slots` returned one slot each, with contexts 16,384 and 8,192 respectively. TextPilot on empty port 8084 rejected `-ReuseOnly` rather than starting. These are observations at verification time, not permanent process IDs.
- The project and parent are not Git worktrees. Historical evidence comes from local artifacts: `knowledge-work/v52/text-8084-20261119-214728/launch.json` records PID 8680 at 21:47:28 local time; its `stderr.log` reaches thread-pool initialization but has no listening or failure line and there is no `ready.json`. The subsequent `text-8084-20261119-214753/` run records PID 9340 on the same port at 21:47:53 and readiness at 21:48:01. This shows two launch attempts, not that the lifetimes overlapped or why the first one ended. The Windows Security log was not readable for process-creation corroboration; no matching llama-server Application crash/WER event was returned in the 21:40–22:00 window. Neither a duplicate-process crash nor an OOM is established by these artifacts.
