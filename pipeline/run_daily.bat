@echo off
REM UK Power Prices — daily pipeline run for Windows Task Scheduler.
REM Schedule: Daily 07:30, "Start in" = this folder. Logs: ..\data\reports\logs\pipeline.log
REM Edit CONDA_ENV if you use a dedicated environment (recommended: ukpp).

set CONDA_ENV=ukpp
set PYTHONIOENCODING=utf-8
cd /d "%~dp0"

call "%USERPROFILE%\anaconda3\Scripts\activate.bat" %CONDA_ENV% 2>nul
if errorlevel 1 call "%USERPROFILE%\anaconda3\Scripts\activate.bat" base

python -m ukpp daily
exit /b %errorlevel%
