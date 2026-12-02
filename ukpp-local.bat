@echo off
REM UK Power Prices - local commands. Run from a terminal in this folder:
REM   ukpp-local check | migrate | portal | stop | tunnel up | tunnel down | tunnel status
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0tools\local\ukpp.ps1" %*
exit /b %errorlevel%
