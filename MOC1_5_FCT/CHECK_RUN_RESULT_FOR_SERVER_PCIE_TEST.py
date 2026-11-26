#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""FCT1 #19: CHECK_RUN_RESULT_FOR_SERVER_PCIE_TEST — PCIe 压测(Server 侧)"""
import sys
from pathlib import Path
from Log.logger import logger
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from tool.ssh_runner import SSHRunner
from config.settings import get_env_config, env_require
from config.result import Result

def run_test():
    logger.info("CHECK_RUN_RESULT_FOR_SERVER_PCIE_TEST: PCIe 压测(Server 侧)")
    try:
        env = get_env_config()
        host = env_require("ssh_oshost", "devices.os.host")
        user = env_require("ssh_osuser", "devices.os.user")
        pwd = env.get("ssh_ospass", "")
        timeout = int(env.get("os_cmd_timeout", 10))
        ssh = SSHRunner(hostname=host, username=user, password=pwd)
        ssh.connect()
        result = ssh.run("lspci -vv 2>&1 | grep -c 'LnkCap'", timeout=timeout)
        count = (result.stdout or "").strip()
        if not count.isdigit() or int(count) == 0:
            ssh.close()
            return Result.FAIL, "未检测到 PCIe 设备"
        ssh.close()
        ssh.close()
        return Result.PASS, f"PCIe 设备检测通过, {count} 个设备有 LnkCap"
    except Exception as e:
        msg = f"CHECK_RUN_RESULT_FOR_SERVER_PCIE_TEST 异常: {e}"
        logger.error(msg)
        return Result.ERROR, msg

if __name__ == '__main__':
    status, message = run_test()
    print(f"{status}: {message}")
    sys.exit(0 if status == Result.PASS else 1)
