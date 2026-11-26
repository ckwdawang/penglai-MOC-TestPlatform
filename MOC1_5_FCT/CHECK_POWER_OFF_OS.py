#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""FCT1: CHECK_POWER_OFF_OS — PC 端 ping 确认 DUT 已关机"""
import sys
from pathlib import Path
from Log.logger import logger
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from config.settings import get_env_config
from config.result import Result

PING_CMD = "ping -n 3 192.168.1.110"


def run_test():
    logger.info("CHECK_POWER_OFF_OS: PC 端 ping 确认 DUT 已关机")
    try:
        env = get_env_config()
        pc_local = env.get("pc_local", False)
        if not pc_local:
            from tool.ssh_runner import SSHRunner
            pc_host = env.get("pc_host", "192.168.1.10")
            pc_user = env.get("pc_user", "root")
            pc_pass = env.get("pc_pass", "")
            pc = SSHRunner(hostname=pc_host, username=pc_user, password=pc_pass)
            pc.connect()
        else:
            from tool.local_runner import LocalRunner
            pc = LocalRunner()
            pc.connect()
        result = pc.run(PING_CMD, timeout=15)
        pc.close()
        output = (result.stdout or "") + (result.stderr or "")
        if result.returncode != 0 or "TTL=" not in output:
            return Result.PASS, f"DUT 已关机 (ping 不通)"
        return Result.FAIL, f"DUT 仍在运行 (ping 有响应)"
    except Exception as e:
        msg = f"CHECK_POWER_OFF_OS 异常: {e}"
        logger.error(msg)
        return Result.ERROR, msg


if __name__ == '__main__':
    status, message = run_test()
    print(f"{status}: {message}")
    sys.exit(0 if status == Result.PASS else 1)
