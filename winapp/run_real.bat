@echo off
rem Double-click to run: real BLE device
setlocal
set PY=C:\Users\Administrator\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\python\python.exe
if not exist "%PY%" set PY=python
"%PY%" "%~dp0atk_hp20.py" %*
if errorlevel 1 pause
