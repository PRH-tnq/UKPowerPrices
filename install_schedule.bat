@echo off
REM Install the daily UK Power Prices update in Windows Task Scheduler (see tools\local\install_schedule.ps1).
REM   install_schedule              daily at 17:30
REM   install_schedule 16:00        daily at another time
REM   install_schedule remove       remove it
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0tools\local\install_schedule.ps1" %*
echo.
pause
