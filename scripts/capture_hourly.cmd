@echo off
rem Hourly young-cohort capture for Windows Task Scheduler.
rem Captures pools born 1-3 hours ago; consecutive runs overlap, so a missed hour is
rem picked up by the next run. The GitHub Actions job (.github/workflows/capture.yml) does
rem the same in the cloud; both share the registry through the `registry` branch, so
rem births are kept when this machine is off.
cd /d "%~dp0.."
".venv\Scripts\python.exe" scripts\sync_registry.py pull >> "data\capture.log" 2>&1
".venv\Scripts\python.exe" -m halflife capture --from-hours 1 --to-hours 3 --source local >> "data\capture.log" 2>&1
rem PUSH-PENDING-APPROVAL ".venv\Scripts\python.exe" scripts\sync_registry.py push --source local >> "data\capture.log" 2>&1
