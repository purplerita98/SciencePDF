@echo off
setlocal EnableExtensions DisableDelayedExpansion
title SciencePDF Review Server
cd /d "D:\Open-Webui\scientific-pdf-pipeline" || goto :error
set "PYTHONPATH="
set "PYTHONHOME="
set "RUN="
if not exist "v4-work\pilot42\live\" goto :missing
for /r "%CD%\v4-work\pilot42\live" %%F in (document.json) do (
    if exist "%%~fF" (
        set "RUN=%%~dpF"
        goto :found
    )
)
goto :missing
:found
rem Remove trailing backslash to avoid Windows argument quoting problems.
set "RUN=%RUN:~0,-1%"
if not exist "%RUN%\document.json" goto :missing
echo SciencePDF Review: http://127.0.0.1:18764/
echo Daten: "%RUN%"
echo Server beenden: Strg+C
start "" /b powershell -NoProfile -Command "for ($i=0; $i -lt 40; $i++) { try { $r=Invoke-WebRequest -Uri 'http://127.0.0.1:18764/' -UseBasicParsing -TimeoutSec 1; if ($r.StatusCode -eq 200) { Start-Process 'http://127.0.0.1:18764/'; break } } catch {}; Start-Sleep -Milliseconds 500 }"
py -3.13 -X utf8 -B -m sciencepdf_v4 serve "%RUN%" --port 18764
if errorlevel 1 goto :error
exit /b 0
:missing
echo Kein document.json unter v4-work\pilot42\live gefunden.
:error
echo Start fehlgeschlagen. Bitte die Meldungen oben pruefen.
pause
exit /b 1
