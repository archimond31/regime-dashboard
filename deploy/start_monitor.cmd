@echo off
rem ============================================================
rem  Login autostart entry for monitor.py (called from shell:startup).
rem  Safe to run twice: monitor uses port 47653 as a single-instance
rem  lock, so a second copy would just log an error. We probe first
rem  and skip silently when one is already running.
rem
rem  Usage:
rem    start_monitor.cmd          -> start if not running
rem    start_monitor.cmd --dry    -> probe and print, do NOT start
rem ============================================================
setlocal
set PYTHONUTF8=1
set PYTHONIOENCODING=utf-8
cd /d "%~dp0.."

set "PY=C:\Users\archimond\AppData\Local\Programs\Python\Python313\python.exe"
if not exist "%PY%" set "PY=python"

if "%~1"=="--dry" set DRY=1

rem connect_ex == 0 means someone is listening on 47653 (already running).
"%PY%" -c "import socket,sys;s=socket.socket();s.settimeout(0.3);r=s.connect_ex(('127.0.0.1',47653));s.close();sys.exit(0 if r==0 else 1)" >nul 2>&1
if not errorlevel 1 goto :already

if defined DRY (
  echo [start_monitor][dry] WOULD START: "%PY%" -u monitor.py
  goto :done
)

start "RegimeMonitor" /min "%PY%" -u monitor.py
echo [start_monitor] monitor.py started (minimized window)
goto :done

:already
echo [start_monitor] already running on port 47653, skip.

:done
endlocal
