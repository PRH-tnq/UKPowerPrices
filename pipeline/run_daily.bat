@echo off
REM UK Power Prices - daily pipeline run for Windows Task Scheduler.
REM Schedule: daily 07:30, "Start in" = this folder. Logs: ..\data\reports\logs\pipeline.log
REM Edit CONDA_ENV if you use a dedicated environment (recommended: ukpp).

set CONDA_ENV=ukpp
set PYTHONIOENCODING=utf-8
cd /d "%~dp0"

call "%USERPROFILE%\anaconda3\Scripts\activate.bat" %CONDA_ENV% 2>nul
if errorlevel 1 call "%USERPROFILE%\anaconda3\Scripts\activate.bat" base

REM Local-portal setup: open the SSH tunnel to the Krystal database for the sync step.
set TUNNEL=0
if exist "%~dp0..\local.settings.json" (
  powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0..\tools\local\ukpp.ps1" tunnel up -Owner daily
  if errorlevel 1 exit /b 1
  set TUNNEL=1
)

python -m ukpp daily
set RC=%errorlevel%

if "%TUNNEL%"=="1" powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0..\tools\local\ukpp.ps1" tunnel down -Owner daily
exit /b %RC%
