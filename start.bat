@echo off
title QQQ Trading System
echo.
echo   QQQ 0DTE v6 Trading System
echo   Breakout + Reversal
echo ========================================
echo.

cd /d D:\qqq-trading-system-main

echo   Script mode: trader_web.py + live_trader.py

echo   Fallback: Web + Trader
echo.
echo [1/2] Starting Web Dashboard...
start "QQQ Web" python trader_web.py
timeout /t 3 /nobreak >nul

echo [2/2] Starting Live Trader...
start "QQQ Trader" python live_trader.py
timeout /t 2 /nobreak >nul

:done
echo.
echo   System launched!
echo   Web: http://127.0.0.1:8080
echo.
echo   Press any key to open browser...
pause >nul
start http://127.0.0.1:8080
