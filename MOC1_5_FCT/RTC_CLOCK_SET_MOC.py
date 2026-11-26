#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""FCT1 #3: RTC_CLOCK_SET_MOC — 设置 RTC 时间并校验"""
import sys
from pathlib import Path
from Log.logger import logger
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from tool.ssh_runner import SSHRunner
from config.settings import get_env_config, env_require
from config.result import Result

def run_test():
    logger.info("RTC_CLOCK_SET_MOC: 设置 RTC 时间并校验")
    try:
        env = get_env_config()
        host = env_require("ssh_oshost", "devices.os.host")
        user = env_require("ssh_osuser", "devices.os.user")
        pwd = env.get("ssh_ospass", "")
        timeout = int(env.get("os_cmd_timeout", 10))
        ssh = SSHRunner(hostname=host, username=user, password=pwd)
        ssh.connect()
        import time, datetime
        now = datetime.datetime.utcnow()
        time_str = now.strftime("%H:%M:%S %Y-%m-%d")
        cmd = f"date -u -s '{time_str}' && hwclock -w && date"
        result = ssh.run(cmd, timeout=timeout)
        if result.returncode != 0:
            ssh.close()
            return Result.FAIL, f"RTC 设置失败: {result.stderr or result.stdout}"
        res2 = ssh.run("date +%s", timeout=timeout)
        if res2.returncode != 0 or not (res2.stdout or "").strip().isdigit():
            ssh.close()
            return Result.FAIL, "RTC 校验: 无法读取 OS 时间"
        os_time = int(res2.stdout.strip())
        real_time = int(time.time())
        diff = abs(os_time - real_time)
        if diff >= 60:
            ssh.close()
            return Result.FAIL, f"RTC 时间偏差 {diff}s >= 60s"
        ssh.close()
        return Result.PASS, f"RTC 时间设置并校验通过, 偏差 {diff}s"
    except Exception as e:
        msg = f"RTC_CLOCK_SET_MOC 异常: {e}"
        logger.error(msg)
        return Result.ERROR, msg

if __name__ == '__main__':
    status, message = run_test()
    print(f"{status}: {message}")
    sys.exit(0 if status == Result.PASS else 1)
