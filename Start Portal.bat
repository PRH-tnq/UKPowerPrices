@echo off
REM UK Power Prices - open the local portal (double-click me).
REM Opens the SSH tunnel to the Krystal database, starts PHP on 127.0.0.1:8088 and opens your browser.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0tools\local\ukpp.ps1" portal
if errorlevel 1 pause
