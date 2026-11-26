#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""FCT1 #18: CHECK_POWER_OFF_MOC — 确认 MOC 已关机(ping 不通)"""
import sys
from pathlib import Path
from Log.logger import logger
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from tool.ssh_runner import SSHRunner
from config.settings import get_env_config
from config.result import Result

def run_test():
    logger.info("CHECK_POWER_OFF_MOC: 确认 MOC 已关机(ping 不通)")
    try:
        env = get_env_config()
        host = env.get("ssh_oshost", "192.168.1.110")
        user = env.get("ssh_osuser", "root")
        pwd = env.get("ssh_ospass", "<REDACTED>")
        timeout = int(env.get("os_cmd_timeout", 10))
        ssh = SSHRunner(hostname=host, username=user, password=pwd)
        ssh.connect()
        import subprocess
        r = subprocess.run(["ping", "-c", "3", "192.168.1.110"], capture_output=True, timeout=15)
        if r.returncode == 0:
            return Result.FAIL, "MOC 仍然在线(ping 通), 关机未完成"
        ssh.close()
        return Result.PASS, "MOC 已关机(ping 不通)"
    except Exception as e:
        msg = f"CHECK_POWER_OFF_MOC 异常: {e}"
        logger.error(msg)
        return Result.ERROR, msg

if __name__ == '__main__':
    status, message = run_test()
    print(f"{status}: {message}")
    sys.exit(0 if status == Result.PASS else 1)
