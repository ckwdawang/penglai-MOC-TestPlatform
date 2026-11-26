#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""FCT1: IPERF_SERVER_ON_PC — 检查 PC 端 iperf3 服务是否运行并启动"""
import sys
import subprocess
import time
from pathlib import Path
from Log.logger import logger
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from config.settings import get_env_config
from config.result import Result

IPERF3_PATH = r"D:\iperf3.20\iperf3.exe"
PS_CMD = "tasklist /fi \"imagename eq iperf3.exe\" 2>nul"


def _is_iperf_running():
    """检查 iperf3 是否已在运行"""
    try:
        r = subprocess.run(PS_CMD, shell=True, stdout=subprocess.PIPE,
                           stderr=subprocess.PIPE, universal_newlines=True, timeout=5)
        return "iperf3.exe" in (r.stdout or "").lower()
    except Exception:
        return False


def _start_iperf_detached():
    """用 subprocess.Popen 脱壳启动 iperf3 -s 后台进程"""
    try:
        proc = subprocess.Popen(
            [IPERF3_PATH, "-s", "-p", "5201"],
            creationflags=subprocess.DETACHED_PROCESS | subprocess.CREATE_NO_WINDOW,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
        )
        logger.info(f"iperf3 后台进程已启动, PID={proc.pid}")
        return True
    except Exception as e:
        logger.error(f"iperf3 启动失败: {e}")
        return False


def run_test():
    logger.info("IPERF_SERVER_ON_PC: 检查 PC 端 iperf3 服务")
    try:
        if _is_iperf_running():
            return Result.PASS, "iperf3 服务已在 PC 端运行"

        if not _start_iperf_detached():
            return Result.FAIL, "iperf3 服务启动失败"

        time.sleep(2)
        if _is_iperf_running():
            return Result.PASS, "iperf3 服务已在 PC 端启动"
        return Result.FAIL, "iperf3 服务启动后未检测到进程"
    except Exception as e:
        msg = f"IPERF_SERVER_ON_PC 异常: {e}"
        logger.error(msg)
        return Result.ERROR, msg


if __name__ == '__main__':
    status, message = run_test()
    print(f"{status}: {message}")
    sys.exit(0 if status == Result.PASS else 1)
