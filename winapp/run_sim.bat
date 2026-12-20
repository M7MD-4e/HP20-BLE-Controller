@echo off
rem Double-click to run: simulated device (no Bluetooth needed)
setlocal
set PY=C:\Users\Administrator\.dsh\dsh-runtimes\dsh-primary-runtime\dependencies\python\python.exe
if not exist "%PY%" set PY=python
"%PY%" "%~dp0atk_hp20.py" --sim %*
if errorlevel 1 pause
