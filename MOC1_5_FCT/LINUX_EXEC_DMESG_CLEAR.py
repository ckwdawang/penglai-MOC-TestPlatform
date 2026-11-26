#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""FCT1 #11: LINUX_EXEC_DMESG_CLEAR — 清除内核日志"""
import sys
from pathlib import Path
from Log.logger import logger
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from tool.ssh_runner import SSHRunner
from config.settings import get_env_config, env_require
from config.result import Result

def run_test():
    logger.info("LINUX_EXEC_DMESG_CLEAR: 清除内核日志")
    try:
        env = get_env_config()
        host = env_require("ssh_oshost", "devices.os.host")
        user = env_require("ssh_osuser", "devices.os.user")
        pwd = env.get("ssh_ospass", "")
        timeout = int(env.get("os_cmd_timeout", 10))
        ssh = SSHRunner(hostname=host, username=user, password=pwd)
        ssh.connect()
        result = ssh.run("dmesg -C", timeout=timeout)
        if result.returncode != 0:
            ssh.close()
            return Result.FAIL, f"dmesg -C 失败: {result.stderr}"
        ssh.close()
        ssh.close()
        return Result.PASS, "内核日志已清除"
    except Exception as e:
        msg = f"LINUX_EXEC_DMESG_CLEAR 异常: {e}"
        logger.error(msg)
        return Result.ERROR, msg

if __name__ == '__main__':
    status, message = run_test()
    print(f"{status}: {message}")
    sys.exit(0 if status == Result.PASS else 1)
