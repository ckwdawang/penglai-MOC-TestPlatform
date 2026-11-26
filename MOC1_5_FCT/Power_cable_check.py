#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""FCT1 #12: Power_cable_check — 检查电源线连接状态"""
import sys
from pathlib import Path
from Log.logger import logger
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from tool.ssh_runner import SSHRunner
from config.settings import get_env_config, env_require
from config.result import Result

def run_test():
    logger.info("Power_cable_check: 检查电源线连接状态")
    try:
        env = get_env_config()
        host = env_require("ssh_oshost", "devices.os.host")
        user = env_require("ssh_osuser", "devices.os.user")
        pwd = env.get("ssh_ospass", "")
        timeout = int(env.get("os_cmd_timeout", 10))
        ssh = SSHRunner(hostname=host, username=user, password=pwd)
        ssh.connect()
        result = ssh.run("ipmitool raw 6 0x52 1 0xc0 1 0x1c", timeout=timeout)
        output = (result.stdout or "").strip()
        if result.returncode != 0:
            ssh.close()
            return Result.FAIL, f"电源线检查命令失败: {result.stderr or output}"
        ssh.close()
        ssh.close()
        return Result.PASS, f"电源线检查通过: {output}"
    except Exception as e:
        msg = f"Power_cable_check 异常: {e}"
        logger.error(msg)
        return Result.ERROR, msg

if __name__ == '__main__':
    status, message = run_test()
    print(f"{status}: {message}")
    sys.exit(0 if status == Result.PASS else 1)
