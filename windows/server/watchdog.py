"""
服务守护 —— 检测 8710 端口是否在跑，不在就自动拉起。

用法：
    python server/watchdog.py          # 前台运行，每 5 秒检查一次
    python server/watchdog.py --once   # 只检查一次

之所以需要它：开发期反复改代码重启服务，用户点「一键更新」时会正好撞上
服务不在线，白屏或报错。守护进程让「服务不在」变成极小概率事件。
"""

from __future__ import annotations

import argparse
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HEALTH_URL = "http://127.0.0.1:8710/api/fx/health"
CHECK_INTERVAL = 5


def is_alive(timeout: float = 1.5) -> bool:
    try:
        with urllib.request.urlopen(HEALTH_URL, timeout=timeout) as r:
            return r.status == 200
    except (urllib.error.URLError, OSError, TimeoutError):
        return False


def start_service() -> subprocess.Popen | None:
    print(f"[watchdog] 服务未响应，正在启动…")
    try:
        proc = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "server.fx_api:app",
             "--host", "127.0.0.1", "--port", "8710"],
            cwd=str(ROOT),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        # 给 uvicorn 一点启动时间
        for _ in range(15):
            time.sleep(1)
            if is_alive():
                print(f"[watchdog] 已启动，PID {proc.pid}")
                return proc
        print("[watchdog] 启动超时，请手动检查 server/fx_api.py 是否报错")
        return proc
    except Exception as e:
        print(f"[watchdog] 启动失败：{e}")
        return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--once", action="store_true", help="只检查一次")
    args = ap.parse_args()

    if args.once:
        print("在线" if is_alive() else "离线")
        return

    print(f"[watchdog] 开始守护 {HEALTH_URL}，每 {CHECK_INTERVAL}s 检查一次")
    proc: subprocess.Popen | None = None
    try:
        while True:
            if not is_alive():
                if proc is not None and proc.poll() is None:
                    print("[watchdog] 进程已退出，准备重启")
                proc = start_service()
            time.sleep(CHECK_INTERVAL)
    except KeyboardInterrupt:
        print("\n[watchdog] 收到中断，退出")


if __name__ == "__main__":
    main()
