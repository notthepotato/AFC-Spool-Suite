@echo off
rem One click: pull the AFC lanes into PrusaSlicer, then start PrusaSlicer.
rem Uses the settings saved by the sync window (printer address, preset, names).
cd /d "%~dp0"
where py >nul 2>nul && (py -3 afc_prusaslicer_sync.py --sync --launch) || (python afc_prusaslicer_sync.py --sync --launch)
if errorlevel 1 pause
