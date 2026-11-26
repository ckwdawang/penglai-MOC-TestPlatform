#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""FCT1 #1: SCAN_PCI_DEVICE_SERVER_OS — 检查 DUT OS 上 PCIe 设备信息"""
import sys
from pathlib import Path
from Log.logger import logger
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from tool.ssh_runner import SSHRunner
from config.settings import get_env_config, env_require
from config.result import Result

def run_test():
    logger.info("SCAN_PCI_DEVICE_SERVER_OS: 检查 DUT OS 上 PCIe 设备信息")
    try:
        env = get_env_config()
        host = env_require("ssh_oshost", "devices.os.host")
        user = env_require("ssh_osuser", "devices.os.user")
        pwd = env.get("ssh_ospass", "")
        timeout = int(env.get("os_cmd_timeout", 10))
        ssh = SSHRunner(hostname=host, username=user, password=pwd)
        ssh.connect()
        result = ssh.run("lspci -vv", timeout=timeout)
        output = result.stdout or ""
        if result.returncode != 0 or not output.strip():
            ssh.close()
            return Result.FAIL, f"lspci 执行失败: {result.stderr or '无输出'}"
        devices = [l for l in output.splitlines() if "Device ID" in l or "LnkCap" in l]
        if not devices:
            ssh.close()
            return Result.FAIL, f"未检测到 PCIe 设备信息"
        ssh.close()
        ssh.close()
        return Result.PASS, f"PCIe 设备检查通过, 检测到 {len(devices)} 个关键字段"
    except Exception as e:
        msg = f"SCAN_PCI_DEVICE_SERVER_OS 异常: {e}"
        logger.error(msg)
        return Result.ERROR, msg

if __name__ == '__main__':
    status, message = run_test()
    print(f"{status}: {message}")
    sys.exit(0 if status == Result.PASS else 1)
