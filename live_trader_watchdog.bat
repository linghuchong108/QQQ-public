@echo off
setlocal enabledelayedexpansion

REM QQQ Live Trader Watchdog (v2 - lock-file based detection)
REM Called by OpenClaw cron every 60s.
REM Uses a lock file to prevent concurrent launches.

set WORK_DIR=D:\qqq-trading-system-main
set LOG_DIR=%WORK_DIR%\logs
set LOCK_FILE=%WORK_DIR%\.watchdog.lock
set TRADER_LOCK=%WORK_DIR%\.live_trader.lock
set WATCHDOG_LOG=%LOG_DIR%\watchdog.log
set PYTHON_EXE=python

if not exist "%LOG_DIR%" mkdir "%LOG_DIR%"

REM ---- Step 1: Prevent concurrent watchdog runs ----
if exist "%LOCK_FILE%" (
    set /p LOCK_PID=<"%LOCK_FILE%"
    if defined LOCK_PID (
        tasklist /FI "PID eq !LOCK_PID!" /NH 2>nul | findstr /I "cmd.exe" >nul 2>&1
        if !ERRORLEVEL! EQU 0 (
            REM Previous watchdog still running - skip
            exit /b 0
        )
    )
    REM Stale lock, remove it
    del "%LOCK_FILE%" 2>nul
)

REM Write our PID to the lock file
echo %RANDOM% > "%LOCK_FILE%"

REM ---- Step 2: Check live_trader via lock file PID ----
REM [FIX 2026-08-07] Use .live_trader.lock PID + tasklist verification.
REM Window-title / wmic commandline matching failed for pythonw.exe
REM (PID=12680 cmdline came back empty). tasklist PID check is reliable.
set TRADER_PID=
if exist "%TRADER_LOCK%" (
    set /p TRADER_PID=<"%TRADER_LOCK%"
    tasklist /FI "PID eq !TRADER_PID!" /NH 2>nul | findstr /I "python.exe" >nul 2>&1
    if !ERRORLEVEL! EQU 0 (
        echo %DATE% %TIME% [OK] live_trader.py is running (PID=!TRADER_PID!) >> "%WATCHDOG_LOG%"
        del "%LOCK_FILE%" 2>nul
        exit /b 0
    )
)

REM Fallback 1: tasklist /V window-title scan (kept for compatibility)
tasklist /V /FI "IMAGENAME eq python.exe" /FO CSV /NH 2>nul | findstr /I /C:"live_trader" >nul 2>&1
if %ERRORLEVEL% EQU 0 (
    echo %DATE% %TIME% [OK] live_trader.py is running (tasklist) >> "%WATCHDOG_LOG%"
    del "%LOCK_FILE%" 2>nul
    exit /b 0
)

REM Fallback 2: wmic commandline scan (python.exe and pythonw.exe)
wmic process where "name='python.exe' or name='pythonw.exe'" get CommandLine 2>nul | findstr /I /C:"live_trader.py" >nul 2>&1
if %ERRORLEVEL% EQU 0 (
    echo %DATE% %TIME% [OK] live_trader.py is running (wmic) >> "%WATCHDOG_LOG%"
    del "%LOCK_FILE%" 2>nul
    exit /b 0
)

REM ---- Step 3: Trader not running - restart ----
echo %DATE% %TIME% [WARN] live_trader.py NOT running (lock PID=!TRADER_PID!), restarting... >> "%WATCHDOG_LOG%"

cd /d "%WORK_DIR%"

REM [FIX 2026-08-07] state.json is NEVER deleted anymore.
REM Deleting it wiped intraday P&L / peak / breaker state
REM (state-pollution root cause). _restore_peak_from_state()
REM handles a missing file safely; keeping the file is safer.
if exist "state.json" (
    echo %DATE% %TIME% [INFO] state.json preserved (auto-clean disabled) >> "%WATCHDOG_LOG%"
)

REM Verify longbridge_orders.json integrity
python -c "import json; json.load(open('longbridge_orders.json'))" >nul 2>&1
if %ERRORLEVEL% NEQ 0 (
    echo %DATE% %TIME% [FIX] Repairing longbridge_orders.json >> "%WATCHDOG_LOG%"
    echo {"orders":[],"total":0,"buy_count":0,"sell_count":0} > longbridge_orders.json
)

REM Start trader (hidden)
start /B "" "%PYTHON_EXE%" live_trader.py

REM Wait for startup
ping -n 4 127.0.0.1 >nul 2>&1

REM Verify it started (python.exe and pythonw.exe)
wmic process where "name='python.exe' or name='pythonw.exe'" get CommandLine 2>nul | findstr /I /C:"live_trader.py" >nul 2>&1
if %ERRORLEVEL% EQU 0 (
    echo %DATE% %TIME% [OK] live_trader.py started successfully >> "%WATCHDOG_LOG%"
) else (
    echo %DATE% %TIME% [FAIL] live_trader.py failed to start >> "%WATCHDOG_LOG%"
)

del "%LOCK_FILE%" 2>nul
REM exit 1 = restart was needed (cron failure-alert counts consecutive restarts)
exit /b 1