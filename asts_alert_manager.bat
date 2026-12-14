@echo off
REM ASTS 价位告警守护进程管理
REM Usage: asts_alert_manager.bat start|stop|status|restart

set LOG_DIR=D:\qqq-trading-system-main\logs
set SCRIPT=D:\qqq-trading-system-main\asts_level_alert.py

if not exist "%LOG_DIR%" mkdir "%LOG_DIR%"

if /I "%1"=="start" (
    echo [ASTS-Alert] Starting...
    start /B pythonw "%SCRIPT%" > "%LOG_DIR%\asts_alert.out" 2> "%LOG_DIR%\asts_alert.err"
    echo [ASTS-Alert] Started. Log: %LOG_DIR%\asts_level_alert.log
    goto :eof
)

if /I "%1"=="stop" (
    echo [ASTS-Alert] Stopping...
    wmic process where "commandline like '%%asts_level_alert%%'" delete >nul 2>&1
    echo [ASTS-Alert] Stopped.
    goto :eof
)

if /I "%1"=="status" (
    wmic process where "commandline like '%%asts_level_alert%%'" get ProcessId,CommandLine 2>nul | findstr asts_level_alert
    if errorlevel 1 (
        echo [ASTS-Alert] NOT RUNNING
    ) else (
        echo [ASTS-Alert] RUNNING
    )
    goto :eof
)

if /I "%1"=="restart" (
    call %0 stop
    timeout /T 2 /NOBREAK >nul
    call %0 start
    goto :eof
)

echo Usage: asts_alert_manager.bat start^|stop^|status^|restart
