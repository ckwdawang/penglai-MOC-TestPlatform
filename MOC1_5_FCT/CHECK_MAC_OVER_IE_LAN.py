#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""FCT1 #7: CHECK_MAC_OVER_IE_LAN — 通过 IPMI LAN 检查 MAC 地址"""
import sys
from pathlib import Path
from Log.logger import logger
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from tool.ssh_runner import SSHRunner
from config.settings import get_env_config, env_require
from config.result import Result

def run_test():
    logger.info("CHECK_MAC_OVER_IE_LAN: 通过 IPMI LAN 检查 MAC 地址")
    try:
        env = get_env_config()
        host = env_require("ssh_oshost", "devices.os.host")
        user = env_require("ssh_osuser", "devices.os.user")
        pwd = env.get("ssh_ospass", "")
        timeout = int(env.get("os_cmd_timeout", 10))
        ssh = SSHRunner(hostname=host, username=user, password=pwd)
        ssh.connect()
        result = ssh.run("ipmitool lan print 1", timeout=timeout)
        output = result.stdout or ""
        if result.returncode != 0 or not output.strip():
            ssh.close()
            return Result.FAIL, f"ipmitool lan print 失败: {result.stderr or '无输出'}"
        if "MAC Address" not in output and "00:00:00:00:00:00" in output:
            ssh.close()
            return Result.FAIL, f"MAC 地址无效: {output[:200]}"
        ssh.close()
        ssh.close()
        return Result.PASS, f"MAC 地址检查通过"
    except Exception as e:
        msg = f"CHECK_MAC_OVER_IE_LAN 异常: {e}"
        logger.error(msg)
        return Result.ERROR, msg

if __name__ == '__main__':
    status, message = run_test()
    print(f"{status}: {message}")
    sys.exit(0 if status == Result.PASS else 1)
