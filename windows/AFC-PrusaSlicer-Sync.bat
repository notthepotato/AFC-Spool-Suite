@echo off
rem Runs the AFC -> PrusaSlicer sync from source (needs Python 3.8+ from python.org,
rem which includes tkinter). The release page also has a ready-made .exe.
cd /d "%~dp0"
where py >nul 2>nul && (py -3 afc_prusaslicer_sync.py %*) || (python afc_prusaslicer_sync.py %*)
if errorlevel 1 pause
