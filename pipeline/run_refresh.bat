@echo off
REM UK Power Prices - update every feed now (started by the portal's "Update all data" button).
REM Progress: ..\data\run\refresh_status.json   Output: ..\data\run\refresh.log

set CONDA_ENV=ukpp
set PYTHONIOENCODING=utf-8
REM The portal sets UKPP_CONFIG to its PHP settings file; the pipeline must use its own config.toml.
set UKPP_CONFIG=
cd /d "%~dp0"

call "%USERPROFILE%\anaconda3\Scripts\activate.bat" %CONDA_ENV% 2>nul
if errorlevel 1 call "%USERPROFILE%\anaconda3\Scripts\activate.bat" base

REM Local-portal setup: open the SSH tunnel to the Krystal database for the sync step.
set TUNNEL=0
if exist "%~dp0..\local.settings.json" (
  powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0..\tools\local\ukpp.ps1" tunnel up -Owner refresh
  if errorlevel 1 exit /b 1
  set TUNNEL=1
)

if not exist "%~dp0..\data\run" mkdir "%~dp0..\data\run"
python -m ukpp refresh > "%~dp0..\data\run\refresh.log" 2>&1
set RC=%errorlevel%

if "%TUNNEL%"=="1" powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0..\tools\local\ukpp.ps1" tunnel down -Owner refresh
exit /b %RC%
