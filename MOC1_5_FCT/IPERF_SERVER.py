#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""FCT1 #16: IPERF_SERVER — 启动 iperf3 服务端"""
import sys
from pathlib import Path
from Log.logger import logger
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from tool.ssh_runner import SSHRunner
from config.settings import get_env_config, env_require
from config.result import Result

def run_test():
    logger.info("IPERF_SERVER: 启动 iperf3 服务端")
    try:
        env = get_env_config()
        host = env_require("ssh_oshost", "devices.os.host")
        user = env_require("ssh_osuser", "devices.os.user")
        pwd = env.get("ssh_ospass", "")
        timeout = int(env.get("os_cmd_timeout", 10))
        ssh = SSHRunner(hostname=host, username=user, password=pwd)
        ssh.connect()
        r = ssh.run("ps aux | grep iperf3 | grep -v grep", timeout=timeout)
        if "iperf3" in (r.stdout or ""):
            ssh.close()
            return Result.PASS, "iperf3 服务端已运行"
        ssh.run("nohup iperf3 -s > /dev/null 2>&1 &", timeout=5, detach=True)
        import time
        time.sleep(3)
        r2 = ssh.run("ps aux | grep iperf3 | grep -v grep", timeout=timeout)
        if "iperf3" not in (r2.stdout or ""):
            ssh.close()
            return Result.FAIL, "iperf3 服务端启动失败"
        ssh.close()
        return Result.PASS, "iperf3 服务端启动成功"
    except Exception as e:
        msg = f"IPERF_SERVER 异常: {e}"
        logger.error(msg)
        return Result.ERROR, msg

if __name__ == '__main__':
    status, message = run_test()
    print(f"{status}: {message}")
    sys.exit(0 if status == Result.PASS else 1)
