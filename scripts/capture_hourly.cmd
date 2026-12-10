@echo off
rem Hourly young-cohort capture for Windows Task Scheduler.
rem Captures pools born 1-3 hours ago; consecutive runs overlap, so a missed hour is
rem picked up by the next run.
cd /d "%~dp0.."
".venv\Scripts\python.exe" -m halflife capture --from-hours 1 --to-hours 3 >> "data\capture.log" 2>&1
