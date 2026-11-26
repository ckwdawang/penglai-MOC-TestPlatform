#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""FCT1 #5: VPD_CHECK_FOR_FPGA_BOARD — 检查 FPGA Board FRU 信息"""
import sys
from pathlib import Path
from Log.logger import logger
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from tool.ssh_runner import SSHRunner
from config.settings import get_env_config, env_require
from config.result import Result

def run_test():
    logger.info("VPD_CHECK_FOR_FPGA_BOARD: 检查 FPGA Board FRU 信息")
    try:
        env = get_env_config()
        host = env_require("ssh_oshost", "devices.os.host")
        user = env_require("ssh_osuser", "devices.os.user")
        pwd = env.get("ssh_ospass", "")
        timeout = int(env.get("os_cmd_timeout", 10))
        ssh = SSHRunner(hostname=host, username=user, password=pwd)
        ssh.connect()
        result = ssh.run("ipmitool fru print 1", timeout=timeout)
        output = result.stdout or ""
        if result.returncode != 0 or not output.strip():
            ssh.close()
            return Result.FAIL, f"FRU 1 读取失败: {result.stderr or '无输出'}"
        required = ["Chassis Part Number", "Board Mfg", "Board Product",
                     "Product Manufacturer", "Product Name"]
        missing = [f for f in required if f not in output]
        if missing:
            ssh.close()
            return Result.FAIL, f"FPGA Board FRU 缺失字段: {missing}"
        ssh.close()
        ssh.close()
        return Result.PASS, "FPGA Board FRU 信息校验通过"
    except Exception as e:
        msg = f"VPD_CHECK_FOR_FPGA_BOARD 异常: {e}"
        logger.error(msg)
        return Result.ERROR, msg

if __name__ == '__main__':
    status, message = run_test()
    print(f"{status}: {message}")
    sys.exit(0 if status == Result.PASS else 1)
