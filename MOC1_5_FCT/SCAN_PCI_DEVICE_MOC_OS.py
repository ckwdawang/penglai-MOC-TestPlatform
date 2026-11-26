#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""FCT1: SCAN_PCI_DEVICE_MOC_OS — 在 MOC 端检查 PCIe 设备"""
import sys
from pathlib import Path
from Log.logger import logger
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from tool.ssh_runner import SSHRunner
from config.settings import get_env_config, env_require
from config.result import Result


def run_test():
    logger.info("SCAN_PCI_DEVICE_MOC_OS: 在 MOC 端检查 PCIe 设备")
    try:
        env = get_env_config()
        host = env_require("ssh_oshost", "devices.os.host")
        user = env_require("ssh_osuser", "devices.os.user")
        pwd = env.get("ssh_ospass", "")
        timeout = int(env.get("os_cmd_timeout", 10))
        ssh = SSHRunner(hostname=host, username=user, password=pwd)
        ssh.connect()
        result = ssh.run("lspci -nn | wc -l", timeout=timeout)
        if result.returncode != 0:
            ssh.close()
            return Result.FAIL, f"lspci 执行失败: {result.stderr or result.stdout}"
        count = (result.stdout or "").strip()
        result2 = ssh.run("lspci -vv", timeout=timeout)
        ssh.close()
        if result2.returncode != 0:
            return Result.FAIL, f"lspci -vv 执行失败: {result2.stderr}"
        pci_count = int(count) if count.isdigit() else 0
        if pci_count < 1:
            return Result.FAIL, f"PCIe 设备数量异常: {pci_count}"
        return Result.PASS, f"MOC 端 PCIe 设备 {pci_count} 个, lspci -vv 正常"
    except Exception as e:
        msg = f"SCAN_PCI_DEVICE_MOC_OS 异常: {e}"
        logger.error(msg)
        return Result.ERROR, msg


if __name__ == '__main__':
    status, message = run_test()
    print(f"{status}: {message}")
    sys.exit(0 if status == Result.PASS else 1)
