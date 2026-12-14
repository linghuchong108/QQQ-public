@echo off
REM QQQ Multi-Factor Analysis Scheduler Manager
REM Usage: scheduler_manager.bat start|stop|status|restart

set LOG_DIR=D:\qqq-trading-system-main\logs
set SCRIPT=D:\qqq-trading-system-main\src\multi_factor_analysis\main.py

if not exist "%LOG_DIR%" mkdir "%LOG_DIR%"

if /I "%1"=="start" (
    echo [Scheduler] Starting...
    start /B pythonw "%SCRIPT%" --mode scheduler > "%LOG_DIR%\scheduler.out" 2> "%LOG_DIR%\scheduler.err"
    echo [Scheduler] Started. Log: %LOG_DIR%\scheduler.out
    goto :eof
)

if /I "%1"=="stop" (
    echo [Scheduler] Stopping...
    wmic process where "commandline like '%%scheduler%%'" delete >nul 2>&1
    echo [Scheduler] Stopped.
    goto :eof
)

if /I "%1"=="status" (
    wmic process where "commandline like '%%scheduler%%'" get ProcessId,CommandLine 2>nul | findstr scheduler
    if errorlevel 1 (
        echo [Scheduler] NOT RUNNING
    ) else (
        echo [Scheduler] RUNNING
    )
    goto :eof
)

if /I "%1"=="restart" (
    call %0 stop
    timeout /T 2 /NOBREAK >nul
    call %0 start
    goto :eof
)

echo Usage: scheduler_manager.bat start^|stop^|status^|restart
