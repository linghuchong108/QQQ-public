@echo off
REM NVDA Intraday Engine Scheduler Manager
REM Usage: nvda_scheduler.bat start|stop|status|restart

set LOG_DIR=D:\qqq-trading-system-main\logs
set SCRIPT=D:\qqq-trading-system-main\src\nvda_intraday\scheduler.py

if not exist "%LOG_DIR%" mkdir "%LOG_DIR%"

if /I "%1"=="start" (
    echo [NVDA-Scheduler] Starting...
    start /B pythonw "%SCRIPT%" > "%LOG_DIR%\nvda_scheduler.out" 2> "%LOG_DIR%\nvda_scheduler.err"
    echo [NVDA-Scheduler] Started. Log: %LOG_DIR%\nvda_scheduler.out
    goto :eof
)

if /I "%1"=="stop" (
    echo [NVDA-Scheduler] Stopping...
    wmic process where "commandline like '%%nvda_intraday.scheduler%%'" delete >nul 2>&1
    echo [NVDA-Scheduler] Stopped.
    goto :eof
)

if /I "%1"=="status" (
    wmic process where "commandline like '%%nvda_intraday.scheduler%%'" get ProcessId,CommandLine 2>nul | findstr nvda_intraday
    if errorlevel 1 (
        echo [NVDA-Scheduler] NOT RUNNING
    ) else (
        echo [NVDA-Scheduler] RUNNING
    )
    goto :eof
)

if /I "%1"=="restart" (
    call %0 stop
    timeout /T 2 /NOBREAK >nul
    call %0 start
    goto :eof
)

echo Usage: nvda_scheduler.bat start^|stop^|status^|restart
