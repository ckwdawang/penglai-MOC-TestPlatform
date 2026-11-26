#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""FCT1 #10: SDR_DUMP_MOC — 检查 SDR Sensor 状态"""
import sys
from pathlib import Path
from Log.logger import logger
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from tool.ssh_runner import SSHRunner
from config.settings import get_env_config, env_require
from config.result import Result

def run_test():
    logger.info("SDR_DUMP_MOC: 检查 SDR Sensor 状态")
    try:
        env = get_env_config()
        host = env_require("ssh_oshost", "devices.os.host")
        user = env_require("ssh_osuser", "devices.os.user")
        pwd = env.get("ssh_ospass", "")
        timeout = int(env.get("os_cmd_timeout", 10))
        ssh = SSHRunner(hostname=host, username=user, password=pwd)
        ssh.connect()
        result = ssh.run("ipmitool sdr list", timeout=timeout)
        output = result.stdout or ""
        if result.returncode != 0 or not output.strip():
            ssh.close()
            return Result.FAIL, f"ipmitool sdr list 失败: {result.stderr or '无输出'}"
        from tool.blacklist_check import parse_sdr_status
        bad, count, ok_count = parse_sdr_status(output)
        if bad:
            ssh.close()
            return Result.FAIL, f"SDR 异常传感器 {len(bad)} 个: {bad[:5]}"
        ssh.close()
        ssh.close()
        return Result.PASS, f"SDR 检查通过: {ok_count} 个传感器正常"
    except Exception as e:
        msg = f"SDR_DUMP_MOC 异常: {e}"
        logger.error(msg)
        return Result.ERROR, msg

if __name__ == '__main__':
    status, message = run_test()
    print(f"{status}: {message}")
    sys.exit(0 if status == Result.PASS else 1)
