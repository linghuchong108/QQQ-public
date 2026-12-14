# -*- coding: utf-8 -*-
"""
QQQ 0DTE Live Trading Watchdog
- Auto-start live_trader.py
- Auto-restart on crash (max 5 times)
- Log all output
"""
import os, sys, time, signal, subprocess
from datetime import datetime

# Windows 中文编码修复
if sys.platform == 'win32':
    try:
        sys.stdout.reconfigure(encoding='utf-8', errors='replace')
        sys.stderr.reconfigure(encoding='utf-8', errors='replace')
    except Exception:
        pass

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
TRADER_SCRIPT = os.path.join(SCRIPT_DIR, "live_trader.py")
LOG_DIR = os.path.join(SCRIPT_DIR, "logs")
MAX_RESTARTS = 5
RESTART_DELAY = 10

# 优先使用hermes venv的python
PYTHON_BIN = "/home/shanhaifeng/.hermes/hermes-agent/venv/bin/python"
if not os.path.exists(PYTHON_BIN):
    PYTHON_BIN = sys.executable

os.makedirs(LOG_DIR, exist_ok=True)
running = True

def signal_handler(sig, frame):
    global running
    running = False
    print("\nStopping...")
    sys.exit(0)

def is_process_alive(pid):
    """检查进程是否存活"""
    if sys.platform == 'win32':
        import ctypes
        kernel32 = ctypes.windll.kernel32
        SYNCHRONIZE = 0x00100000
        handle = kernel32.OpenProcess(SYNCHRONIZE, False, pid)
        if handle:
            kernel32.CloseHandle(handle)
            return True
        return False
    else:
        try:
            os.kill(pid, 0)
            return True
        except OSError:
            return False

# 注册信号处理器
if hasattr(signal, 'SIGTERM'):
    signal.signal(signal.SIGTERM, signal_handler)
signal.signal(signal.SIGINT, signal_handler)

print("=" * 50)
print("QQQ 0DTE Watchdog")
print(f"Script: {TRADER_SCRIPT}")
print(f"Logs: {LOG_DIR}")
print(f"Max restarts: {MAX_RESTARTS}")
print("=" * 50)

restart_count = 0

while running and restart_count < MAX_RESTARTS:
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    log_file = os.path.join(LOG_DIR, f"trader_{ts}.log")

    print(f"\nStarting trader (attempt #{restart_count+1}) at {datetime.now().strftime('%H:%M:%S')}")
    print(f"Log: {log_file}")

    try:
        log_fh = open(log_file, "w", encoding="utf-8")
        env = os.environ.copy()
        env['PYTHONUNBUFFERED'] = '1'
        env['PYTHONIOENCODING'] = 'utf-8'
        proc = subprocess.Popen(
            [PYTHON_BIN, '-u', TRADER_SCRIPT],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            cwd=SCRIPT_DIR,
            env=env,
            text=True,
            bufsize=1,
            encoding="utf-8",
            errors="replace",
        )

        trader_pid = proc.pid
        print(f"  Trader PID: {trader_pid}")

        # 读取输出 + 定期检查进程存活
        import threading
        output_done = threading.Event()

        def read_output():
            try:
                for line in proc.stdout:
                    print(line, end="")
                    log_fh.write(line)
                    log_fh.flush()
            except:
                pass
            output_done.set()

        reader = threading.Thread(target=read_output, daemon=True)
        reader.start()

        # 主循环：等待进程退出，每30秒检查存活
        while proc.poll() is None:
            try:
                time.sleep(30)
                # 检查state.json心跳是否过期（辅助判断）
                state_file = os.path.join(SCRIPT_DIR, 'state.json')
                if os.path.exists(state_file):
                    try:
                        import json
                        with open(state_file, 'r', encoding='utf-8') as f:
                            st = json.load(f)
                        hb = st.get('heartbeat', 0)
                        hb_age = time.time() - hb if hb > 0 else 999
                        if hb_age > 120:
                            print(f"  [WATCHDOG] Warning: heartbeat stale {hb_age:.0f}s")
                    except:
                        pass
            except KeyboardInterrupt:
                proc.terminate()
                break

        exit_code = proc.returncode
        log_fh.close()

    except Exception as e:
        exit_code = -1
        print(f"Exception: {e}")

    if exit_code == 0:
        print("Trader exited normally")
        break
    else:
        restart_count += 1
        print(f"\n[!] Trader CRASHED (exit_code={exit_code})")
        print(f"[!] Last log: {log_file}")
        # 写入crash记录
        crash_log = os.path.join(LOG_DIR, "crash_history.log")
        with open(crash_log, "a", encoding="utf-8") as cf:
            cf.write(f"{datetime.now().isoformat()} | exit_code={exit_code} | attempt={restart_count}\n")
        if restart_count < MAX_RESTARTS and running:
            print(f"[!] Restarting in {RESTART_DELAY}s... ({restart_count}/{MAX_RESTARTS})")
            time.sleep(RESTART_DELAY)
        else:
            print(f"[!] Max restarts ({MAX_RESTARTS}) reached, stopping watchdog")

print("\nWatchdog stopped")
