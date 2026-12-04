@echo off
powershell.exe -NoProfile -ExecutionPolicy RemoteSigned -File "%~dp0Start-Console.ps1" -Open
if errorlevel 1 pause
